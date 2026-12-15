# Chạy k6 cho Cinema API

Các kịch bản gọi API đang chạy; chúng không tự khởi động ứng dụng hay PostgreSQL. Theo `docs/phase-1/SPEC.md` mục 16, workload hỗn hợp và tranh ghế cần Booking API đã tích hợp theo contract. Script không giả lập thành công khi server chưa có các route đó.

## Chuẩn bị

Dùng môi trường đo riêng. Seed tạo phim, phòng, suất chiếu và user tải; nó không xóa dữ liệu hiện có. Fixture local chứa JWT nên đã được ignore, không commit hoặc chia sẻ file này.

Cần Node.js 18+, k6, Java và PostgreSQL. Trên Kaggle, khởi động PostgreSQL và Spring Boot theo hướng dẫn môi trường trước. Tạo một Admin từ biến `DEMO_ADMIN_USERNAME`/`DEMO_ADMIN_PASSWORD`, rồi:

~~~bash
export BASE_URL=http://127.0.0.1:8080
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD='mat-khau-local'
export MOVIE_COUNT=1000
export DELETED_COUNT=50
export SEED_SCOPE=all
export VUS=50
node load-test/seed.mjs
export FIXTURES="$(pwd)/load-test/fixtures.local.json"
~~~

Có thể đặt `ADMIN_TOKEN` thay cho username/password. Seed đầy đủ tạo fixture cho tối đa 50 VU: hai nhóm user/ghế cho warm-up và đo, cùng chín ghế contention riêng. Token hết hạn sau một giờ; seed lại hoặc chạy `node load-test/refresh-tokens.mjs` để cấp token mới.

## Smoke và tải đọc Movie

`smoke.js` tạo, đọc Public, sửa, kiểm tra validation và xóa mềm một phim. `movie-read.js` dùng 50% GET danh sách và 50% GET chi tiết, không gửi JWT cho GET Movie.

~~~bash
k6 run --include-system-env-vars load-test/smoke.js
k6 run --include-system-env-vars load-test/movie-read.js
~~~

Lượt thử nhanh có thể đặt `MOVIE_COUNT=5`, `DELETED_COUNT=0`, `WARMUP_SECONDS=0`, `DURATION_SECONDS=5`; không dùng lượt này làm baseline.

## Tải hỗn hợp Booking

`booking.js` lặp tỷ trọng đúng theo SPEC: 35% danh sách phim, 25% lịch chiếu, 25% trạng thái ghế, 10% POST booking và 5% danh sách booking của user. Mỗi user dùng ghế riêng; các booking được hủy trước lượt đặt kế tiếp và khi teardown. Cleanup tạo thêm request ngoài tỷ trọng workload, nên phải ghi nhận khi phân tích.

Booking hiện trả các booking của user đã đăng nhập tại `GET /api/v1/bookings`; kịch bản dùng đúng route này và hủy các booking của tài khoản fixture chuyên dụng:

~~~bash
k6 run --include-system-env-vars load-test/booking.js
~~~

## E7 idempotency

`idempotency.js` cho nhiều VU gửi đồng thời cùng user, key và payload. Kỳ vọng đúng một response `201 Created`; các response còn lại phải là `200 OK`, có `Idempotency-Replayed: true` và đều chứa `bookingId`. Teardown hủy booking vừa tạo.

Khi kiểm tra nhiều API instance, đặt `BASE_URL` tới nginx/load balancer. Có thể truyền một UUID cố định qua `IDEMPOTENCY_KEY` để đối chiếu bản ghi PostgreSQL sau lượt chạy:

~~~bash
export VUS=10
export IDEMPOTENCY_KEY=550e8400-e29b-41d4-a716-446655440000
k6 run --include-system-env-vars load-test/idempotency.js
~~~

## Tranh ghế

Mỗi lượt dùng nhiều user tranh đúng một ghế: kỳ vọng một 201 và N−1 lỗi 409 có mã `SEAT_ALREADY_BOOKED`. Dùng `CONTENTION_RUN_INDEX` khác nhau từ 1 tới 9 để mỗi lượt có ghế mới. Giữ booking thắng lại để đối chiếu PostgreSQL bằng `verify-contention.sql`; sau khi đã lưu bằng chứng mới dọn dữ liệu lượt thử.

~~~bash
export VUS=10
export CONTENTION_RUN_INDEX=1
k6 run --include-system-env-vars load-test/contention.js
~~~

Chạy ma trận 10/25/50 VU, ba lượt mỗi mức, với index 1–9. Không chạy lại cùng index trước khi hoàn tất vì ghế của lượt thắng vẫn được giữ.

## Dataset lớn (S7, Pha 2)

`SEED_SCOPE=large` tạo mọi thứ của `all` và thêm dataset lớn cho E4 và S5 (xem `docs/phase-2/ke-hoach-thuc-nghiem.md` mục 8). Mọi booking đi qua API thật, nên dữ liệu tuân đúng quy tắc nghiệp vụ, constraint và hủy mềm.

~~~bash
export SEED_SCOPE=large VUS=50
node load-test/seed.mjs
~~~

Mặc định: 4 phòng × 300 ghế (15 hàng × 20, 2 hàng cuối VIP), 30 ngày × 20 suất (600 suất, bắt đầu từ 2 ngày sau), lấp 78% ghế mỗi suất, hủy khoảng 43% booking rồi đặt lại ghế trống, nên khoảng 200.000 dòng `booking_seats` với khoảng 30% đã hủy. 20 user "nặng" có 200–500 booking mỗi người, phần còn lại chia cho 300 user thường.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `LARGE_DAYS`, `LARGE_SHOWTIMES_PER_DAY`, `LARGE_ROOMS` | 30, 20, 4 | Số ngày, suất mỗi ngày, số phòng (mỗi phòng tối đa khoảng 7 suất/ngày) |
| `LARGE_ROWS`, `LARGE_SEATS_PER_ROW`, `LARGE_VIP_ROWS` | 15, 20, 2 | Sơ đồ ghế mỗi phòng |
| `LARGE_MOVIES` | 50 | Số phim đầu tiên được xếp suất |
| `LARGE_FILL_RATIO`, `LARGE_CANCELLED_SHARE` | 0.78, 0.3 | Tỷ lệ ghế được đặt; tỷ lệ dòng `booking_seats` đã hủy |
| `LARGE_HEAVY_USERS`, `LARGE_HEAVY_MIN_BOOKINGS`, `LARGE_HEAVY_MAX_BOOKINGS`, `LARGE_NORMAL_USERS` | 20, 200, 500, 300 | Phân bố booking theo user |
| `SEED_CONCURRENCY`, `SEED_RANDOM` | 8, 42 | Số request song song; seed ngẫu nhiên (cùng giá trị thì cùng kế hoạch dữ liệu) |

Fixture có thêm `showtimes` (600 suất kèm `movieId`, `date`), `heavyUsers` (có token, dùng cho đo `GET /bookings`) và `largeStats` (số liệu thực tế đã tạo, thời gian seed). Ghi `largeStats` vào báo cáo. Nếu seed quá lâu, giảm `LARGE_DAYS` hoặc `LARGE_FILL_RATIO` và ghi lại cấu hình đã dùng. `refresh-tokens.mjs` làm mới cả token của `heavyUsers`.

## Stress tải đọc (S5, Pha 2)

`stress-read.js` dùng open model (`ramping-arrival-rate`): k6 giữ đúng tốc độ gửi kể cả khi API chậm, nên điểm bão hòa hiện ra bằng latency tăng và request bị thiếu. Tỷ trọng giống phần đọc của `booking.js`: khoảng 41% danh sách phim, 29,5% lịch chiếu, 29,5% trạng thái ghế, không cần JWT. Với fixture `large`, mỗi request chọn ngẫu nhiên một trong các suất.

~~~bash
export STAGES=250,500,1000,1500,2000,3000 STAGE_SECONDS=60 RAMP_SECONDS=10 MAX_VUS=600
k6 run --include-system-env-vars load-test/stress-read.js
python load-test/run-baseline.py --scenario stress-read --api-pid "$API_PID" --database-pid "$DATABASE_PID"
~~~

Warm-up 30 giây ở bậc đầu, sau đó mỗi bậc giữ `STAGE_SECONDS`; khoảng chuyển bậc (`RAMP_SECONDS`) bị loại khỏi số liệu. Summary JSON có bảng `stages` (tốc độ đạt được, p50/p95/p99, lỗi kỹ thuật, tỷ lệ thiếu request) và `metadata.maxSustainableRate`: bậc cao nhất mà nó và mọi bậc thấp hơn đều đạt p95 < `READ_P95_MS` (500), lỗi kỹ thuật < 1% và thiếu request < 1%. Tỷ lệ thiếu = `1 − requests / (targetRate × STAGE_SECONDS)`, vì `dropped_iterations` của k6 không tách được theo bậc.

k6 luôn trả mã thành công với S5 khi script chạy hết: vượt SLO ở bậc cao là kết quả cần đo, không phải lỗi. Với runner, mỗi lượt là một lần chạy đủ các bậc (`stress-read-run1..3`), không dùng `--levels`. Trên Kaggle, theo dõi CPU của k6 trong CSV tài nguyên: nếu k6 gần bão hòa CPU trước API thì ghi nhận giới hạn công cụ, không kết luận API đã bão hòa.

## Suất chiếu hot (S2, Pha 2)

`hot-showtime.js` đo số booking mỗi giây mà **một suất chiếu** xử lý được, dùng để so các cách khóa A/B/C của E1 (xem [báo cáo Pha 2](../docs/phase-2/bao-cao-phase-2.md)). Open model `constant-arrival-rate` ở một tốc độ cố định `RATE`. Mỗi iteration, VU đặt **ghế riêng của mình** trong suất hot rồi hủy ngay, nên các request không tranh ghế mà chỉ xếp hàng trên khóa suất chiếu.

Seed riêng bằng `SEED_SCOPE=hot`: tạo mọi thứ của `all`, thêm một phòng `HOT_SEATS` ghế (mặc định 400, `HOT_SEATS_PER_ROW` 20) và một suất chiếu, mỗi ghế gắn với một user riêng. Fixture có `hot.showtimeId` và `hot.users` (có token; `refresh-tokens.mjs` làm mới cả nhóm này).

~~~bash
export SEED_SCOPE=hot HOT_SEATS=400
node load-test/seed.mjs
export RATE=100 MAX_VUS=300 WARMUP_MAX_VUS=50
k6 run --include-system-env-vars load-test/hot-showtime.js
python load-test/run-baseline.py --scenario hot-showtime --levels 25 50 100 200 400 --api-pid "$API_PID" --database-pid "$DATABASE_PID"
~~~

Mỗi VU luôn dùng user và ghế số `exec.vu.idInTest`, nên `WARMUP_MAX_VUS + MAX_VUS` phải không lớn hơn số user hot; script dừng ngay ở `setup` nếu vượt. Hết VU là dấu hiệu bão hòa: k6 bỏ iteration và `missingRate` tăng. Với runner, `--levels` của S2 là **số booking/giây** (1–5000), mỗi mức chạy warm-up 30 giây và đo 120 giây (`hot-showtime-100rps-run1`...).

Summary JSON có `result`: tốc độ đạt được (số POST 201 / giây), POST p50/p95/p99, p95 nửa đầu và nửa sau pha đo, p95 DELETE, `droppedIterations`, `missingRate`, `seatConflicts` (phải bằng 0 vì không ai tranh ghế) và `sustainable` (p95 POST < `BOOKING_P95_MS` 1000, lỗi kỹ thuật < 1%, thiếu < 1%, không có status ngoài dự kiến). Như S5, k6 không báo lỗi khi một mức vượt SLO; kết luận nằm trong summary.

Hủy mềm giữ lại dòng đã giải phóng, nên `booking_seats` tăng liên tục trong S2. Runner ghi số dòng trước và sau mỗi lượt vào `*-table-rows.json`; so p95 nửa đầu và nửa sau để biết latency có trôi theo kích thước bảng không.

## Quá tải (S6, Pha 2)

`overload.js` đo hành vi khi tải đọc vượt điểm bão hòa, dùng cho E3 (`docs/phase-2/ke-hoach-thuc-nghiem.md` mục 7). Tỷ trọng request giống S5. `429` là phản hồi hợp lệ (throttling của E3 dùng nó để từ chối bớt tải), nên script tách ba loại: **accepted** (2xx), **rejected** (429) và **failed** (5xx, timeout, lỗi kết nối).

Hai chế độ, chọn bằng `PROFILE`:

| `PROFILE` | Hình dạng tải | Biến chính (mặc định) |
|---|---|---|
| `steady` | Warm-up ở `WARMUP_RATE` (300) rồi giữ `RATE` trong `DURATION_SECONDS` | `RATE` 1500, `DURATION_SECONDS` 120 |
| `spike` | `BASE_RATE` trong `BEFORE_SECONDS`, vọt lên `SPIKE_RATE` trong `SPIKE_SECONDS`, rồi về `BASE_RATE` trong `AFTER_SECONDS` | 500 → 2000 → 500; 60 / 60 / 120 giây; cửa sổ `WINDOW_SECONDS` 10 |

~~~bash
export PROFILE=steady RATE=1500 MAX_VUS=1500
k6 run --include-system-env-vars load-test/overload.js
python load-test/run-baseline.py --scenario overload --levels 1500 2000 --api-pid "$API_PID" --database-pid "$DATABASE_PID"
python load-test/run-baseline.py --scenario overload-spike --api-pid "$API_PID" --database-pid "$DATABASE_PID"
~~~

Summary JSON có `result.windows`: với mỗi cửa sổ (`steady`, hoặc `before`, `spike`, `after-0`, `after-10`…), gồm tốc độ thực gửi, **goodput** (2xx/giây), tỷ lệ rejected, tỷ lệ failed, tỷ lệ thiếu request, và p50/p95/p99 **chỉ tính trên request accepted**, để 429 trả nhanh không kéo p95 xuống. Với `spike` có thêm `recoverySeconds`: thời điểm sau spike mà từ đó mọi cửa sổ đều có p95 ≤ min(`READ_P95_MS`, `RECOVERY_FACTOR` × p95 trước spike) và không có request failed; `null` nếu chưa hồi phục trong `AFTER_SECONDS`.

Với runner, `--scenario overload` nhận `--levels` là **req/s** (1–5000), mỗi mức warm-up 30 giây + đo 120 giây (`overload-1500rps-run1`...). `--scenario overload-spike` là một lần chạy đủ chu kỳ mỗi lượt (`overload-spike-run1`...), không dùng `--levels`. Đặt mức tải theo điểm bão hòa của S5 (1,5× và 2×). Nên seed `large` để cùng dataset với S5:

~~~bash
python load-test/run-matrix.py --app-ref phase-1-baseline --app-ref phase-2-ratelimit \
  --scenario overload --levels 1500 2000 --seed-scope large --repeats 3 --database-pid "$DATABASE_PID"
~~~

Quá tải làm nhiều request chờ lâu, nên `MAX_VUS` cần đủ lớn (mặc định 1500); hết VU thì k6 bỏ iteration và `missingRate` tăng. Như S5, k6 không báo lỗi khi vượt SLO; kết luận nằm trong summary.

## Danh sách booking (E4, Pha 2)

`bookings-read.js` đo danh sách booking có phân trang trên dataset `large`, dùng để so `phase-1-baseline` với `phase-2-query` (`docs/phase-2/ke-hoach-thuc-nghiem.md` mục 8). Closed model như `movie-read.js`, think time 100 ms, chỉ đọc. Runner có hai kịch bản, đo riêng để thời gian sort và đếm toàn bảng của Admin không che chi phí N+1:

| `--scenario` | Endpoint | Trang được đọc |
|---|---|---|
| `bookings-read` | `GET /api/v1/bookings`, mỗi request chọn ngẫu nhiên một trong các `heavyUsers` (200–500 booking) | Mọi trang của user đó |
| `admin-bookings-read` | `GET /api/v1/admin/bookings`, cần `ADMIN_USERNAME`/`ADMIN_PASSWORD` hoặc `ADMIN_TOKEN` | `ADMIN_PAGES` trang đầu (mặc định 10) |

~~~bash
python load-test/run-matrix.py --app-ref phase-1-baseline --app-ref phase-2-query \
  --scenario bookings-read --levels 10 25 50 --repeats 3 --database-pid "$DATABASE_PID"
~~~

`--seed-scope auto` tự chọn `large`. `PAGE_SIZE` (1–100, mặc định 20) quyết định số query của bản N+1: mỗi booking trong trang thêm một query lấy ghế. Mỗi response được kiểm tra đúng số phần tử và đúng `meta`, nên không chạy kịch bản có ghi song song. `target`, `pageSize` và `adminPages` được ghi trong `metadata` của summary.

## Baseline lặp và tài nguyên trên Kaggle/Linux

Commit code, seed script và k6 trước khi đo. Tạo fixture một lần với `VUS=50`; không seed lại giữa các lượt booking. Truyền PID tiến trình Java/PostgreSQL để runner lấy CPU/RSS của API, DB và chính k6:

~~~bash
python load-test/run-baseline.py --scenario booking --api-pid "$API_PID" --database-pid "$DATABASE_PID"
python load-test/run-baseline.py --scenario contention --api-pid "$API_PID" --database-pid "$DATABASE_PID"
python load-test/run-baseline.py --scenario overlap --levels 25 50 --api-pid "$API_PID" --database-pid "$DATABASE_PID"
~~~

Mặc định chạy 10/25/50 VU, ba lượt mỗi mức: warm-up 30 giây và đo 120 giây cho Movie/Booking, không warm-up và đo 60 giây cho `overlap` (S4, có thể ghi đè thời lượng đo bằng `DURATION_SECONDS`). Contention là batch một lần/VU, dùng chín ghế fixture riêng. Kết quả raw k6, summary, log, CSV tài nguyên và `environment.json` được lưu trong `load-test/results/` (không commit raw result nếu có credential hoặc dữ liệu nhạy cảm).

Ghi cùng commit, dataset, CPU/vCPU/quota, RAM, Java, PostgreSQL, k6, JVM flags, pool, thời lượng, warm-up và think time. Throughput lấy từ `measured_requests / 120`; lọc CPU/RSS theo timestamp phase `measure`, không lấy trung bình gồm warm-up. `summedRssMiB` có thể đếm trùng trang nhớ chia sẻ.

Trên Windows, dùng `run-baseline.ps1` với PID tiến trình Java. Nếu PostgreSQL chạy trong Docker, thêm `-DockerContainerNames btl-ktpm-db-1` để ghi `docker stats` theo giây vào CSV riêng. Khi chạy k6 thủ công, thêm `--include-system-env-vars` để script nhận fixture, URL và mức VU từ shell.

### Theo dõi PostgreSQL và Prometheus trên Kaggle

Runner Python mặc định lấy thêm ba nhóm bằng chứng trong mỗi lượt chạy:

- `*-postgres.csv`: mỗi giây ghi số backend chờ lock, số connection active và `idle in transaction` từ `pg_stat_activity`.
- `*-deadlocks.json`: bộ đếm `pg_stat_database.deadlocks` trước/sau và chênh lệch của lượt chạy.
- `*-prometheus.txt`: raw snapshot của `/actuator/prometheus` mỗi 5 giây.

Runner gọi CLI `psql`; trên Kaggle CLI này đã được cài cùng PostgreSQL. Cấu hình kết nối bằng biến chuẩn của PostgreSQL. Có thể dùng trực tiếp các biến `DB_URL`, `DB_USERNAME`, `DB_PASSWORD` của ứng dụng; runner tự đọc JDBC URL, hoặc khai báo rõ:

~~~bash
export PGHOST=127.0.0.1
export PGPORT=5432
export PGDATABASE=cinema_load
export PGUSER=cinema_load
export PGPASSWORD='mat-khau-local'
export PROMETHEUS_URL=http://127.0.0.1:8080/actuator/prometheus

python load-test/run-baseline.py --scenario booking \
  --api-pid "$API_PID" --database-pid "$DATABASE_PID"
~~~

Password không được ghi vào `environment.json`. Có thể đổi chu kỳ bằng `--postgres-interval`, `--prometheus-interval` và timeout bằng `--monitor-timeout`. Chỉ dùng `--skip-postgres` hoặc `--skip-prometheus` cho lượt chẩn đoán không dùng làm evidence chính thức.

Các file monitor có timestamp UTC. Khi tổng hợp, đối chiếu timestamp với raw k6 có tag `phase=measure`; runner không tự suy đoán ranh giới pha vì `setup()` của từng kịch bản có thời lượng khác nhau.

### Chạy nhiều tag trong cùng phiên Kaggle

`run-matrix.py` giữ công cụ đo ở một checkout riêng và lần lượt build các tag/nhánh ứng dụng trong checkout khác. Mỗi phiên bản được reset schema `cinema_load*`, seed lại, chạy API, đo rồi dừng trước khi chuyển sang phiên bản tiếp theo:

~~~bash
python load-test/run-matrix.py \
  --app-ref phase-1-baseline \
  --app-ref feature/phase2-idempotency \
  --scenario contention \
  --levels 2 \
  --repeats 3 \
  --database-pid "$DATABASE_PID" \
  --movie-count 5 \
  --deleted-count 0
~~~

Đây là cấu hình xác nhận nhanh, không phải số liệu chính thức. Khi đo chính thức, dùng dataset và mức tải đã chốt trong kế hoạch. Script chỉ cho phép reset PostgreSQL ở host local và database có tên bắt đầu bằng `cinema_load`; checkout ứng dụng có thay đổi tracked cũng bị từ chối để tránh mất dữ liệu.

Mỗi `environment.json` ghi `appRef`, `appGitCommit` và `harnessGitCommit`. Manifest `load-test/results/matrix-*/matrix.json` liên kết từng phiên bản với thư mục evidence và log API tương ứng. Notebook `cinema-kaggle-cpu.ipynb` cài môi trường rồi gọi đúng quy trình này. Chọn thí nghiệm bằng biến `EXPERIMENT` ở ô code đầu (`e1`, `e1-reverse`, `e2`, `e3`, `e4`, `e7`, `final` hoặc `e1-quick`).

`--seed-scope` chọn dataset: `auto` (mặc định, `movie` cho movie-read và `all` cho các kịch bản khác), `movie`, `all` hoặc `large`. Với `large`, chỉnh kích thước bằng các biến `LARGE_*` ở mục S7; manifest ghi thêm `seed.largeStats` cho từng phiên bản. S5 chạy qua matrix như sau (chỉnh `STAGES` theo bậc cần đo):

~~~bash
export STAGES=250,500,1000,1500,2000,3000 STAGE_SECONDS=60 RAMP_SECONDS=10
python load-test/run-matrix.py \
  --app-ref phase-1-baseline \
  --scenario stress-read \
  --seed-scope large \
  --repeats 3 \
  --database-pid "$DATABASE_PID"
~~~

Seed `large` chạy lại cho mỗi phiên bản vì schema bị reset; tính thời gian seed (xem `seed.largeStats.seedSeconds`) vào ngân sách phiên Kaggle.

S2 qua matrix: `--seed-scope auto` tự chọn `hot`, và `--levels` là số booking/giây. Ví dụ so A với B của E1:

~~~bash
export HOT_SEATS=400 MAX_VUS=300 WARMUP_MAX_VUS=50
python load-test/run-matrix.py \
  --app-ref phase-1-baseline \
  --app-ref phase-2-share-lock \
  --scenario hot-showtime \
  --levels 25 50 100 200 400 \
  --repeats 3 \
  --database-pid "$DATABASE_PID"
~~~

### Hạ tầng scale local bằng Docker

Để chạy thêm Prometheus/Grafana, thêm `-Observability` vào hai script dưới đây.
Dashboard được provision tự động, không yêu cầu E7.
Dashboard tổng thể ở `http://127.0.0.1:3000/d/cinema-phase2`; dashboard S6 với bốn panel 2×2 ở `http://127.0.0.1:3000/d/cinema-s6-spike`.

`compose.scale.yaml` dựng PostgreSQL, Redis, hai API instance và nginx. Script PowerShell khởi động API 1 trước, chờ Flyway và readiness hoàn tất, rồi mới khởi động API 2 và nginx:

~~~powershell
powershell -ExecutionPolicy Bypass -File load-test/local/start-scale.ps1
powershell -ExecutionPolicy Bypass -File load-test/local/verify-scale.ps1
~~~

Các địa chỉ mặc định:

- nginx: `http://127.0.0.1:8080`
- API 1: `http://127.0.0.1:8081`
- API 2: `http://127.0.0.1:8082`
- PostgreSQL: `127.0.0.1:55432`
- Redis: `127.0.0.1:56379`

Nginx trả header `X-Cinema-Upstream` để xác nhận request được phân phối. `/actuator/*` không được proxy công khai; runner lấy Prometheus trực tiếp từ từng API. Dừng demo nhưng giữ volume PostgreSQL:

~~~powershell
powershell -ExecutionPolicy Bypass -File load-test/local/stop-scale.ps1
~~~

Chỉ khi muốn xóa database demo mới thêm `-RemoveVolumes`.

### Hạ tầng scale trên Kaggle

Kaggle không dùng Docker cho phép đo E6. Notebook gọi `setup-infrastructure.sh` để cài và kiểm tra nginx, Redis và `taskset` trực tiếp. Có thể chạy thủ công:

~~~bash
bash load-test/kaggle/setup-infrastructure.sh
bash load-test/kaggle/start-infrastructure.sh
curl -fsS http://127.0.0.1:8080/nginx-health
redis-cli -h 127.0.0.1 -p 6379 ping
~~~

`run-pinned.sh` ghim một tiến trình vào core chỉ định, ví dụ `bash load-test/kaggle/run-pinned.sh 0 java -jar app.jar`. Cấu hình mặc định dành core 2 cho Redis và core 3 cho nginx; API 1/API 2 sẽ dùng core 0/1 khi triển khai E6. Dừng hạ tầng bằng:

~~~bash
bash load-test/kaggle/stop-infrastructure.sh
~~~

Redis trong phần này là hạ tầng cho E2/E6, không phải nguồn sự thật của E7 idempotency.

Điền [mẫu báo cáo](../docs/phase-1/bao-cao-hieu-nang-mau.md) sau ba lượt mỗi mức. Báo p50/p95/p99, throughput, lỗi kỹ thuật, lỗi nghiệp vụ và tài nguyên; với contention ghi số winner, conflict đúng mã và xác nhận DB không có ghế bị giữ trùng. Chưa chạy thì để là chưa đo.
