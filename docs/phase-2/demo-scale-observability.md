# Demo GĐ3: hai API, nginx và observability

Nhánh triển khai `feature/phase2-infrastructure-observability` bắt đầu từ commit
`607adda` của `feature/phase2-measurement-infrastructure`, kế thừa cả runner ma trận
và công cụ Kaggle. Phần bổ sung gồm healthcheck, dependency khởi động tuần tự và
Prometheus/Grafana. Nhánh này không chứa implementation/migration E7; tag
`phase-2-idempotency` được giữ riêng để đo theo work plan.

## Thành phần

- `compose.scale.yaml` là stack độc lập: PostgreSQL, Redis, `api1`, `api2`, nginx.
- `compose.observability.yaml` là **overlay cho compose.scale.yaml**, bổ sung
  Prometheus, Grafana và profile `observability` cho cả hai API.
- `api2` chờ readiness của `api1` để Flyway và demo Admin seeder hoàn thành trước
  khi instance thứ hai khởi động. Quy tắc này cũng áp dụng khi chạy compose trực tiếp.
- Hai API dùng chung database và JWT secret; nginx round-robin, không sticky session.
- Prometheus scrape trực tiếp `api1:8080` và `api2:8080` mỗi 5 giây, gắn nhãn
  `instance=api1/api2`. Nginx trả 404 cho `/actuator` và `/actuator/*`.
- Các cổng publish chỉ bind `127.0.0.1`. Đây là cấu hình demo local.

Redis đã sẵn sàng và hai API có `SPRING_DATA_REDIS_HOST=redis`,
`SPRING_DATA_REDIS_PORT=6379`. Source hạ tầng hiện chưa có implementation cache
E2; cần ghép cache Movie/Theater cùng cấu hình Caffeine/Redis trước khi so sánh
cache trong E6. Có Redis chạy chưa chứng minh cache đang được sử dụng.

## Khởi động và kiểm tra trên Windows

Yêu cầu Docker Desktop chạy Linux containers, Docker Compose có hỗ trợ `--wait`.
Chạy từ thư mục gốc repository:

```powershell
.\load-test\local\start-scale.ps1 -Observability
.\load-test\local\verify-scale.ps1 -Observability
```

Nếu chỉ cần hai API/nginx/Redis, bỏ `-Observability` ở cả hai lệnh.
Script kiểm tra hai readiness endpoint, response qua hai upstream khác nhau,
nginx chặn actuator và Redis PONG. Với `-Observability`, script còn kiểm tra
hai target scrape UP, histogram HTTP trên cả hai instance, metric JVM/Hikari/booking,
p95 phim có giá trị hữu hạn, datasource và dashboard được provision trong Grafana.
Metric idempotency không bắt buộc. Chỉ khi chạy công cụ trên source E7 mới thêm
`-IncludeIdempotency` vào `verify-scale.ps1 -Observability` để kiểm tra thêm counter E7.

| Dịch vụ | URL local mặc định |
|---|---|
| API qua nginx | http://127.0.0.1:8080 |
| API 1 trực tiếp | http://127.0.0.1:8081 |
| API 2 trực tiếp | http://127.0.0.1:8082 |
| Prometheus targets | http://127.0.0.1:9090/targets |
| Dashboard Grafana | http://127.0.0.1:3000/d/cinema-phase2 |
| PostgreSQL | `127.0.0.1:55432`, database/user `cinema` |
| Redis | `127.0.0.1:56379` |

Grafana mặc định: `admin` / `cinema-local-1234`. Demo Admin API mặc định:
`admin` / `demo-pass-1234`. Có thể đặt `GRAFANA_ADMIN_USER`,
`GRAFANA_ADMIN_PASSWORD`, `DEMO_ADMIN_USERNAME`, `DEMO_ADMIN_PASSWORD` trước khi chạy.
Grafana chỉ dùng biến Admin khi khởi tạo database lần đầu; nếu đã đổi password
trong UI, dùng password hiện tại cho script kiểm tra.

Các cổng có thể đổi qua `SCALE_NGINX_PORT`, `SCALE_API1_PORT`, `SCALE_API2_PORT`,
`SCALE_DB_PORT`, `SCALE_REDIS_PORT`, `PROMETHEUS_PORT`, `GRAFANA_PORT`.
Nếu compose một instance cũ đang chiếm 8080, đặt ví dụ `$env:SCALE_NGINX_PORT='18080'`.
JVM mặc định mỗi API là `-Xms256m -Xmx768m`, tùy chỉnh bằng `SCALE_JAVA_TOOL_OPTIONS`.

Để chạy song song với stack E7, dùng project, image và cổng riêng. Project khác
tạo volume database/Prometheus/Grafana riêng, tránh dùng lại schema có migration E7:

```powershell
$env:SCALE_PROJECT_NAME = 'cinema-phase2-infra-check'
$env:SCALE_API_IMAGE = 'cinema-phase2-infra-api:local'
$env:SCALE_NGINX_PORT = '18080'
$env:SCALE_API1_PORT = '18081'
$env:SCALE_API2_PORT = '18082'
$env:SCALE_DB_PORT = '55433'
$env:SCALE_REDIS_PORT = '56380'
$env:PROMETHEUS_PORT = '19090'
$env:GRAFANA_PORT = '13000'
.\load-test\local\start-scale.ps1 -Observability
.\load-test\local\verify-scale.ps1 -Observability
```

Giữ các biến này khi chạy script dừng. Các ví dụ URL ở phần khác dùng cổng mặc định;
nếu đổi cổng, thay URL tương ứng. Với compose trực tiếp, truyền `-p` bằng giá trị
`SCALE_PROJECT_NAME`; biến này được các script PowerShell sử dụng.

## Chạy trực tiếp bằng Docker Compose

```powershell
docker compose -p cinema-phase2-scale -f compose.scale.yaml -f compose.observability.yaml config --quiet
docker compose -p cinema-phase2-scale -f compose.scale.yaml -f compose.observability.yaml up -d --build --wait --wait-timeout 240
docker compose -p cinema-phase2-scale -f compose.scale.yaml -f compose.observability.yaml ps
```

Dùng cùng project name và cả hai file khi thao tác stack có observability.
Để xem lỗi, thay `ps` bằng `logs --tail 100 api1 api2 prometheus grafana`.

## Dashboard và traffic

Datasource có UID `cinema-prometheus`, tự trỏ tới `http://prometheus:9090`.
Dashboard có UID `cinema-phase2`, tự xuất hiện trong folder Cinema, không cần import JSON.
File nguồn: `load-test/observability/grafana/dashboards/cinema-phase2.json`.

11 panel gồm scrape health, RPS theo instance/status, p95 theo route, tỷ lệ 5xx,
booking thành công/tranh ghế, Hikari active/idle/max/pending, JVM heap,
CPU tiến trình và thời gian pause GC. Bộ lọc instance hỗ trợ từng API hoặc cả hai.
p95 tính từ histogram được gộp bucket giữa các instance; các request actuator
không tính vào RPS và p95 API. HTTP `409` nằm ở panel status/metric nghiệp vụ,
không bị tính là lỗi server `5xx`.

Profile `observability` bật histogram `http.server.requests` với khoảng bucket
1 ms–5 giây để Prometheus tính p95. Profile này không tự mở endpoint hoặc bật
export ở `prod`. Khi đo overhead E5, giữ nguyên tag, dataset và histogram config
giữa hai lượt; chỉ thay `MANAGEMENT_PROMETHEUS_METRICS_EXPORT_ENABLED`.

Sau khi khởi động, tạo traffic qua nginx rồi chờ ít nhất 2–4 lần scrape:

```powershell
1..30 | ForEach-Object {
    Invoke-RestMethod 'http://127.0.0.1:8080/api/v1/movies?page=1&pageSize=20' | Out-Null
    Start-Sleep -Milliseconds 200
}
```

Với k6, đặt `BASE_URL` tới nginx và dùng fixture được seed trên **database của
stack này** theo [hướng dẫn load test](../../load-test/README.md). Tải đọc tạo
metric HTTP/JVM/Hikari; cần chạy booking/contention/idempotency để thấy counter
nghiệp vụ tăng. Panel p95 có thể trống khi không có request trong cửa sổ đang xem.
Dashboard chung không phụ thuộc counter idempotency.

Cache hit ratio và số request bị throttling từ chối chưa có metric implementation trên tag này;
bổ sung panel khi ghép E2/E3. Demo chưa thay thế phép đo E6 trên Kaggle có ghim
CPU. Công cụ Kaggle và notebook đã commit của nhánh hạ tầng được kế thừa nguyên trạng;
notebook người dùng đang sửa ở worktree gốc không được đưa vào thay đổi này.

## Dừng và dữ liệu

```powershell
.\load-test\local\stop-scale.ps1 -Observability
```

Mặc định giữ volume PostgreSQL, Prometheus và Grafana để lần sau tiếp tục dùng.
Chỉ thêm `-RemoveVolumes` khi muốn xóa dữ liệu demo và khởi tạo lại toàn bộ.
Redis không lưu bền, nên cache sẽ mất khi container bị tạo lại.

Máy kiểm tra có `JAVA_HOME` mặc định trỏ Java 17; khi chạy Maven cần trỏ biến này
tới JDK 21. Image Docker tự build bằng JDK 21, không phụ thuộc Java trên máy host.

## Kiểm thử bản hạ tầng độc lập ngày 01/12/2026

Các kết quả dưới đây chạy trên source kế thừa nhánh hạ tầng, không chứa E7:

| Kiểm tra | Kết quả |
|---|---|
| `mvnw.cmd -B verify` với Java 21 và Testcontainers | 224 test, 0 failure/error/skipped |
| `python -m unittest discover -s load-test/tests -p 'test_*.py' -v` | 5 test pass |
| `node load-test/tests/client-check.mjs` | 6 kịch bản client k6 pass, gồm các ca âm |
| Compose ghép và parser PowerShell | Hợp lệ |
| Build image, chạy stack có observability | 7 service healthy, hai API sẵn sàng |
| `verify-scale.ps1 -Observability` | Hai upstream, actuator 404, Redis PONG, hai scrape target, histogram/p95, JVM/Hikari/booking, provisioning Grafana |
| `promtool check config`, `nginx -t` | Pass |
| Tùy chọn `-IncludeIdempotency` trên source không E7 | Từ chối đúng vì thiếu counter E7 |
| Chạy/dừng chế độ scale cơ bản, không observability | Pass |
| Dừng stack observability với ghi log PowerShell 5.1 | Pass, giữ volume |

Kiểm tra S1 local chạy `contention.js` với 10 VU, một iteration/VU qua nginx:
đúng 1 winner, 9 conflict `SEAT_ALREADY_BOOKED`, 0 kết quả bất thường. SQL
`verify-contention.sql` xác nhận `active_claims=1`, `confirmed_bookings=1`,
`duplicate_groups=0`. Database mới chỉ có Flyway tới V10 và không có bảng
`booking_idempotency`.

Stack kiểm thử dùng project `cinema-phase2-infra-check`, image và cổng riêng như
ví dụ ở trên. Sau khi kiểm tra, container kiểm thử được dừng, volume được giữ.
Không dùng lại database hoặc container E7. Fixture/JWT và raw log ở đường dẫn
được Git ignore; không đưa vào commit.

Đây là kiểm thử chức năng local. Chưa đo overhead E5 hoặc thông lượng E6 trên
Kaggle, chưa xác nhận so sánh Caffeine/Redis và cửa sổ dữ liệu cũ.

## Ghép source

Nhánh `feature/phase2-infrastructure-observability` có thể review làm PR công cụ
vào `main`: kế thừa ba commit hạ tầng sau `main`, thêm compose/dashboard/script,
không đưa implementation E7 hay thay đổi nghiệp vụ vào. Backend metric E5 và
runner thu thập metric đã có trong `main`.

Giữ nguyên `phase-1-baseline` và `phase-2-idempotency` để đo. Theo work plan,
GĐ4 sau phiên 2 mới ghép các phương án được giữ thành cấu hình tổng hợp; GĐ5
merge các phương án được giữ vào `main` và gắn tag `phase-2-final`.
