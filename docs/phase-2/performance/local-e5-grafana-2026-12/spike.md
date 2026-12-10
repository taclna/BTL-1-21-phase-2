# Minh chứng E5 trên Grafana local: tải đọc tăng đột ngột

Ngày 10/12/2026, 15:25–15:26 (UTC+7), chạy kịch bản S6 có sẵn `load-test/overload.js` qua nginx tới hai API instance. Chọn `PROFILE=spike`, tải mục tiêu 200 → 2.000 → 200 req/s trong 20 → 20 → 30 giây, giới hạn k6 tối đa 400 VU, không có warm-up. Cùng stack Prometheus/Grafana và fixture đã dùng trong [ca tranh ghế](README.md).

| Pha | Tốc độ thực gửi (req/s) | p95 request được nhận (ms) | `429` | Lỗi kỹ thuật |
|---|---:|---:|---:|---:|
| Trước spike | 199,6 | 9,7 | 0% | 0% |
| Trong spike | 1.525,5 | 664,9 | 0% | 0% |
| 10 giây đầu sau spike | 297,9 | 33,7 | 0% | 0% |
| Từ giây thứ 10 sau spike | 200,0 | 5,2 | 0% | 0% |

[Số liệu từng cửa sổ](overload-spike.csv) lấy từ summary k6. Khi tải tăng, dashboard Grafana cho thấy request của **cả hai API** tăng lên khoảng 800 req/s mỗi instance, p95 theo route tăng tới khoảng 500–600 ms, CPU API tăng tới khoảng 40% trên mỗi instance. Các đường đều giảm khi tải trở lại mức thường:

- [Request/s theo instance](overload-rps.png)
- [p95 theo route](overload-p95.png)
- [CPU của từng API](overload-cpu.png)

Ảnh chụp trực tiếp từ Grafana, chọn cả hai instance và khoảng cố định 15:24:52–15:26:27 (UTC+7). Grafana hiển thị các chuỗi thời gian theo cửa sổ scrape/histogram nên p95 trên ảnh không trùng chính xác với p95 tổng hợp của k6. Dashboard **cho phép quan sát** đỉnh tải và hồi phục; chưa cấu hình alert tự động.

Giới hạn: k6 chạm trần 400 VU và chỉ gửi được 1.525,5/2.000 req/s mục tiêu trong pha spike (thiếu 23,72%). Vì vậy đây là minh chứng quan sát tải cao, không phải phép đo công suất tối đa của API. Không có `429` hoặc `5xx` nên lượt này không chứng minh Grafana phát hiện phản hồi từ chối quá tải; tín hiệu quan sát được là p95 và CPU tăng. Sau lượt thử, cả hai API và Prometheus/Grafana vẫn healthy.

Để chạy lại từ thư mục gốc repository, dùng stack và fixture theo [hướng dẫn ca tranh ghế](README.md), rồi chạy:

```powershell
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
k6 run --include-system-env-vars load-test/overload.js
```
