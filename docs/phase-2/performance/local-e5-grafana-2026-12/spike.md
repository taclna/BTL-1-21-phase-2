# Minh chứng E5 trên Grafana local: tải đọc tăng đột ngột

Ngày 15/12/2026, 23:42:52–23:44:02 (UTC+7), chạy S6 `load-test/overload.js` qua nginx tới hai API. Tải mục tiêu 200 → 2.000 → 200 req/s trong 20 → 20 → 30 giây, tối đa 400 VU, không có warm-up. Fixture `all` tạo ngày 10/12, volume PostgreSQL được dùng lại.

**Cấu hình của ảnh minh chứng:** cùng image hiện tại, profile `local,observability`, nhưng tắt Caffeine (`SPRING_CACHE_TYPE=none`) và tắt throttling (`CINEMA_RATE_LIMIT_ENABLED=false`) bằng [overlay S6](../../../../load-test/observability/compose.s6-evidence.yaml). Chọn cấu hình này để quan sát độ trễ tăng khi tải đọc dồn vào DB. Đây là lượt đối chứng phục vụ minh chứng E5, không đại diện cho cấu hình ghép cuối đã bật E2/E3.

| Pha | Tốc độ thực gửi (req/s) | p95 phía k6 (ms) | Tải thiếu | `429` | Lỗi kỹ thuật |
|---|---:|---:|---:|---:|---:|
| Trước spike | 199,0 | 29,4 | 0,50% | 0% | 0% |
| Trong spike | 1.179,0 | 768,9 | 41,05% | 0% | 0% |
| 10 giây đầu sau spike | 282,8 | 320,3 | 0% | 0% | 0% |
| Từ giây thứ 10 sau spike | 200,0 | 6,8 | 0% | 0% | 0% |

[Số liệu từng cửa sổ](overload-spike-2026-12-15.csv) lấy từ summary k6 của đúng lượt này. K6 có 15.592 dropped iterations trong cả lượt; 400 VU không đủ giữ tải mục tiêu khi độ trễ tăng. Chênh lệch 41,05% so với 2.000 req/s còn bao gồm đoạn chuyển tải một giây trong cửa sổ spike. Tốc độ ở cửa sổ đầu sau spike có thể vượt 200 req/s do đoạn giảm tải và request đang hoàn tất. Hồi phục về ngưỡng p95 ≤ 2 lần pha trước từ cửa sổ `after-10`.

![Dashboard Grafana S6: request/s, p95, CPU và tỷ lệ 5xx](s6-spike-dashboard-2026-12-15-v2.png)

Ảnh chụp trực tiếp từ dashboard [Cinema S6 - Spike evidence](../../../../load-test/observability/grafana/dashboards/cinema-s6-spike.json), chọn cả hai instance và khoảng cố định 23:43:02–23:44:07 (UTC+7). Khoảng ảnh bắt đầu sau khi API khởi động, vẫn gồm tải trước spike, spike và pha hồi phục. Request/s mỗi API lên khoảng 600–630; p95 theo route phía API lên khoảng 450–560 ms; CPU tiến trình khoảng 44–45% mỗi instance trong spike; `API 5xx ratio` giữ ở 0%. p95 của Grafana được tổng hợp theo route và histogram phía server nên khác p95 HTTP phía k6. Đây là minh chứng quan sát tải tăng và hồi phục; không phải đo công suất tối đa hoặc chứng minh cảnh báo tự động.

## Kiểm tra chênh lệch với các lượt trước

Lượt ngày 10/12 có p95 spike 664,9 ms. Lượt 23:23 ngày 15/12 có 4,3 ms. Tra dữ liệu lịch sử Prometheus ở lượt cũ vẫn thấy metrics CPU/request, nhưng không thấy `cache_gets_total` hoặc `cinema_rate_limit_in_flight`; lượt mới có cả hai. Đây là bằng chứng hai runtime không tương đương về các tính năng/metrics này. Lượt cũ không lưu image ID và cấu hình runtime, nên không thể xác nhận tuyệt đối cấu hình cũ chỉ từ summary k6.

Để kiểm tra, chạy bốn lượt sau trên cùng image, fixture và profile tải, mỗi lần chỉ chạy một k6:

| Lượt | Cache | Throttling | Trạng thái API | 2xx/s trong spike | p95 2xx (ms) | 429 |
|---|---|---|---|---:|---:|---:|
| Kiểm tra mặc định | Caffeine | Bật, 32/instance | Đã chạy ổn định | 1.950,5 | 5,2 | 0% |
| Minh chứng S6 | Tắt | Tắt | Khởi động lại trước lượt | 1.179,0 | 768,9 | 0% |
| Đối chứng throttling | Tắt | Bật, 32/instance | Khởi động lại trước lượt | 548,4 | 453,0 | 65,41% |
| Khôi phục mặc định | Caffeine | Bật, 32/instance | Khởi động lại trước lượt | 1.857,3 | 164,3 | 0% |

[Metadata và kết quả bốn lượt](s6-configuration-audit.json) lưu image ID, checksum JAR, cấu hình, commit và các cửa sổ k6. Thời gian chờ semaphore là 50 ms; khi hết thời gian chờ trả 429. Cùng cấu hình cache/throttling nhưng trạng thái API khác nhau cũng cho kết quả khác rõ. Vì vậy không quy toàn bộ chênh lệch 664,9 → 4,3 ms cho cache hoặc riêng rate limit. Các lượt không warm-up và chỉ chạy một lần/cấu hình, nên bảng này dùng chẩn đoán và minh bạch điều kiện đo, không dùng kết luận mức cải thiện hiệu năng. Stack đã được khôi phục về Caffeine và throttling bật sau khi đo.

## Chạy lại đúng cấu hình minh chứng

Từ thư mục gốc repo, dùng fixture theo [hướng dẫn ca tranh ghế](README.md). Khởi động hai API với overlay đã khai báo rõ cache/throttling:

```powershell
docker compose -p cinema-phase2-scale -f compose.scale.yaml -f compose.observability.yaml -f load-test/observability/compose.s6-evidence.yaml up -d --build --wait
$env:BASE_URL = 'http://127.0.0.1:8080'
$env:FIXTURES = (Resolve-Path 'load-test/fixtures.local.json').Path
$env:PROFILE = 'spike'
$env:BASE_RATE = '200'
$env:SPIKE_RATE = '2000'
$env:BEFORE_SECONDS = '20'
$env:SPIKE_SECONDS = '20'
$env:AFTER_SECONDS = '30'
$env:WARMUP_SECONDS = '0'
$env:WINDOW_SECONDS = '10'
$env:MAX_VUS = '400'
$env:GIT_COMMIT = (git rev-parse HEAD)
k6 run --include-system-env-vars load-test/overload.js
```

Mở `http://127.0.0.1:3000/d/cinema-s6-spike` và chọn khoảng thời gian của lượt chạy. Sau khi đo, khôi phục cấu hình mặc định:

```powershell
docker compose -p cinema-phase2-scale -f compose.scale.yaml -f compose.observability.yaml up -d --no-build --no-deps --wait api1 api2
```
