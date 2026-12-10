# Bản đồ nút thắt của phương án A

> Sản phẩm của CP2 ([work_plan.md](work_plan.md) GĐ2) · Người 2 · 01/12/2026 (cập nhật cùng ngày với lượt thử E2)\
> Trạng thái: **sơ bộ**, từ hai lượt chạy thử trên Kaggle. Đủ để chốt mức tải cho GĐ4. Số liệu chính thức ở [ket-qua.md](ket-qua.md).\
> Số liệu từng lượt: [lượt thử A](performance/trial-2026-12-01-a-summary.csv) · [lượt thử E2](performance/trial-2026-12-01-e2-summary.csv)

## 1. Tóm tắt

| Câu hỏi | Trả lời từ lượt thử |
|---|---|
| A có bán trùng ghế không? | Không. Mọi lượt: 0 xung đột ghế, 0 lỗi kỹ thuật, 0 deadlock, 0 status ngoài dự kiến |
| Đặt vé trên một suất gãy ở đâu? (S2) | **Giữa 50 và 100 booking/giây.** Ở 100/s, request chờ khóa suất chiếu chiếm hết 10 connection Hikari, p95 POST tăng 8–30 lần so với mức 50/s |
| Đọc gãy ở đâu? (S5) | **Quanh 1000 req/s.** Ổn định tới 1000; ở 1250 p95 lên 254–385 ms và thiếu 6,5–7,9% request; A không vượt được khoảng 1150–1180 req/s |
| Nút thắt khi đọc nằm ở đâu? | **CPU của cả máy**, chia giữa API, PostgreSQL và k6 trên 4 vCPU. Riêng DB chưa bận (CPU tối đa khoảng 20%), nhưng tổng CPU tối đa của ba tiến trình vượt 100% máy |
| Cache (E2) có giúp không? | **Có, rõ rệt** trong lượt thử: điểm bão hòa từ 1000 lên **≥ 1500 req/s** (chưa chạm trần); p95 ở 1000 req/s từ khoảng 27 ms xuống 5–12 ms; CPU DB giảm khoảng 3 lần |

Ý nghĩa cho các thí nghiệm: nút thắt rõ nhất khi ghi là **khóa cả suất chiếu cộng với connection pool** (E1). Khi đọc, cache giảm việc ở cả API lẫn DB nên giải phóng CPU dùng chung, và E2 có cơ sở để giữ nếu lượt đo chính thức xác nhận.

## 2. Môi trường và cách chạy

| Mục | Giá trị |
|---|---|
| Ứng dụng | `phase-1-baseline` (`ad9548ad`), tức phương án A; lượt E2 thêm `feat/e2-movie-cache` (`93eb080`, A + cache Theater và Movie) |
| Harness | Nhánh `feature/phase2-s2-hot-showtime` (`649c306`), chạy qua `run-matrix.py` |
| Máy | Kaggle CPU: Intel Xeon 2,2 GHz, 4 vCPU (quota 4,0), 32 GB RAM |
| Phần mềm | OpenJDK 21.0.13, k6 2.4.0, PostgreSQL theo gói của phiên (runner chưa ghi được phiên bản, xem mục 7) |
| JVM, pool | `-Xms256m -Xmx768m`, Hikari mặc định 10 connection |
| Vị trí | API, PostgreSQL và k6 cùng chạy trên 4 vCPU đó |
| Notebook | `ohuyhonggg/cinema-phase2-s5-s2-trial` (A, khoảng 38 phút) và `ohuyhonggg/cinema-phase2-e2-trial` (A so với cache, khoảng 30 phút), đều private |

| Kịch bản | Cấu hình lượt thử |
|---|---|
| S5 `stress-read.js` | Seed `large` thu nhỏ: 5 ngày, 100 suất, 320 user, 7.539 booking, 33.277 dòng `booking_seats` (29,7% đã hủy), seed mất 79–83 giây. Lượt A: bậc 100/250/500/1000 req/s; lượt E2: bậc 500/750/1000/1250/1500 req/s. Mỗi bậc 30 giây, 3 lượt |
| S2 `hot-showtime.js` | Seed `hot`: 400 ghế, 400 user. Các mức 25/50/100 booking/s, warm-up 30 giây + đo 120 giây, 3 lượt mỗi mức |

## 3. S2: đặt vé trên một suất hot

| Mức (booking/s) | Đạt được | POST p95 3 lượt (ms) | DELETE p95 (ms) | Chờ khóa tối đa | Connection hoạt động tối đa |
|---|---|---|---|---|---|
| 25 | 25,0 | 13,7 / 12,2 / 11,8 | 10–12 | 0 | 1 |
| 50 | 50,0 | 11,8 / 11,7 / 15,0 | 10–13 | 0–1 | 1–2 |
| 100 | 99,8–100 | **264,5 / 101,5 / 355,2** | **21–271** | **9** | **10** |

Đọc kết quả:

- **H1 đúng, nhưng ngưỡng thấp hơn ước lượng.** E1 dự đoán A bão hòa quanh 200–300 booking/s. Thực tế p95 đã tăng mạnh ở 100/s, và mỗi giây vẫn chạy hết số booking chỉ nhờ request xếp hàng chờ.
- **H3 đúng: hàng đợi chiếm hết connection pool.** Có tới 9 request cùng chờ khóa trong khi pool chỉ có 10 connection. DELETE không cần khóa suất chiếu nhưng p95 vẫn lên tới 271 ms vì phải chờ connection. Ở tải hỗn hợp (S3), request đọc cũng sẽ bị kéo chậm theo cách này.
- **Bảng lớn dần chưa phải yếu tố chính.** Ở 25 và 50/s, p95 hai nửa pha đo bằng nhau. Ở 100/s, chênh lệch hai nửa không theo một chiều (293→120, 72→158, 272→371), giống nhiễu của hàng đợi hơn là bảng lớn dần.
  - Lưu ý: runner chạy các mức nối nhau trên cùng database, nên các lượt 100/s chạy khi `booking_seats` đã có 34k–78k dòng.
- **Tính đúng:** 0 xung đột ghế và 0 deadlock ở mọi mức.

## 4. S5: stress tải đọc của A

Gộp hai lượt thử (lượt A và phần A trong lượt E2), mỗi bậc 3 lượt:

| Bậc (req/s) | Đạt được | p95 (ms) | p99 cao nhất (ms) | Thiếu request | Đạt |
|---|---|---|---|---|---|
| 100–250 | đủ | 4,5 – 4,9 | 8,1 | ≤ 0,27% | 6/6 |
| 500 | đủ | 5,1 – 7,5 | 21,0 | ≤ 0,27% | 6/6 |
| 750 | đủ | 9,1 / 9,8 / 10,5 | 17,9 | 0% | 3/3 |
| 1000 | 948–1000 | 26 – 56; một lượt **271** | 420,3 | 0–5,2% | 5/6 |
| 1250 | 1151–1169 | **254 / 385 / 360** | 572 | **6,5–7,9%** | 0/3 |
| 1500 | 1145–1177 | **701 / 696 / 695** | 940 | **21,6–23,7%** | 0/3 |

Đọc kết quả:

- **Điểm bão hòa nằm quanh 1000 req/s.** Từ 1250 trở lên, A không theo kịp tốc độ gửi (chỉ đạt khoảng 1150–1180 req/s) và latency tăng vọt.
- **Nút thắt là CPU của cả máy, không riêng DB.** Trong lượt E2, CPU tối đa của API khoảng 52–71%, DB 20–22%, k6 khoảng 42% (đơn vị: phần trăm của cả 4 vCPU). Cộng lại vượt 100%, nghĩa là ba tiến trình đang tranh nhau CPU. DB không chờ khóa, chỉ dùng 2–3 connection, nên bản thân DB chưa phải chỗ nghẽn; nhưng mỗi request đọc vẫn tốn CPU ở cả API (Hibernate, JDBC, chuyển entity sang model, JSON) lẫn DB.
- Bản trước của tài liệu này kết luận "DB nhàn nên cache có thể không giúp nhiều". Kết luận đó **sai**, vì chỉ nhìn CPU của DB mà chưa cộng tổng CPU cả máy. Lượt thử E2 ở mục 5 cho thấy điều ngược lại.
- **Giới hạn của số liệu:** CPU được lấy mẫu cho cả lượt, chưa tách theo bậc. Lượt chính thức cần lọc CSV tài nguyên theo thời gian từng bậc, hoặc dùng metrics của E5.

## 5. Lượt thử E2: A so với cache

Cùng phiên Kaggle, cùng dataset, S5 với các bậc 500–1500 req/s, mỗi phiên bản 3 lượt.

| Bậc (req/s) | A: p95 3 lượt (ms) | A + cache: p95 3 lượt (ms) |
|---|---|---|
| 500 | 5,5 / 6,0 / 5,1 | 2,9 / 2,5 / 2,5 |
| 750 | 9,1 / 9,8 / 10,5 | 3,5 / 3,6 / 3,5 |
| 1000 | 29,0 / 27,2 / 26,0 | 5,7 / 5,2 / 12,2 |
| 1250 | 254 / 385 / 360, thiếu 6,5–7,9% ✗ | 13,2 / 9,1 / 11,2 ✓ |
| 1500 | 701 / 696 / 695, thiếu 21–24% ✗ | 21,4 / 19,4 / 19,6 ✓ |
| `maxSustainableRate` | **1000** (3/3 lượt) | **≥ 1500** (3/3 lượt, chưa chạm trần) |

| CPU (trung vị / tối đa trong lượt, % của 4 vCPU) | A | A + cache |
|---|---|---|
| API | 30–38 / 52–71 | 21–23 / 36–67 |
| DB | 12–13 / 20–22 | **4 / 7–8** |
| k6 | 25 / 42 | 29 / 46 |

Đọc kết quả:

- **Throughput bền vững tăng ít nhất 1,5 lần.** Bản có cache vẫn đạt đủ 1500 req/s với p95 khoảng 20 ms, trong khi A dừng ở khoảng 1150–1180 req/s.
- **CPU DB giảm khoảng 3 lần, CPU API cũng giảm** dù xử lý nhiều request hơn ở các bậc cao. Cache bỏ qua cả chặng đi xuống database, nên giải phóng CPU dùng chung cho cả ba tiến trình.
- **Hit ratio** (bộ đếm cộng dồn qua 3 lượt): `movie-lists` khoảng 100%, `theater-schedules` và `theater-showtimes` khoảng 99%. `movie-details` bằng 0 là đúng, vì S5 không đọc chi tiết phim.
- **Tính đúng:** 0 lỗi kỹ thuật, 0 deadlock ở cả hai phiên bản.

Lưu ý trước khi coi đây là kết luận:

- **S5 thuận lợi cho cache:** không có thao tác ghi trong lúc đo, chỉ đọc trang 1 của danh sách phim và chỉ có 100 suất. Lượt chính thức cần thêm S3 ở 50 VU (có ghi) như kế hoạch mục 6.
- **Trên dataset đầy đủ, `maximumSize=1000` có thể không đủ.** `theater-schedules` có key theo (phim, ngày): khoảng 50 phim × 30 ngày = 1.500 key, vượt giới hạn, nên cache sẽ phải bỏ bớt key và hit ratio giảm.
- **Ở 1500 req/s, k6 đã dùng tới khoảng 46% CPU.** Muốn tìm trần thật của bản có cache, các bậc cao hơn có thể bị giới hạn bởi chính k6 chứ không phải API.
- Nhánh cache tách từ `main` (sau `phase-1-baseline`), có thêm vài thay đổi không liên quan tới đọc, ví dụ method khóa chia sẻ của Theater chưa được dùng. Tag `phase-2-cache` chính thức nên tách từ `phase-1-baseline`.

## 6. Hệ quả cho từng thí nghiệm

| Thí nghiệm | Hệ quả từ bản đồ này |
|---|---|
| E1 tranh ghế | Có cơ sở rõ nhất. A gãy ở 50–100 booking/s vì khóa cả suất và cạn pool, đúng chỗ B và C nhắm tới. Cần đo các mức quanh điểm gãy |
| E2 cache | Lượt thử cho thấy cải thiện rõ (≥ 1,5 lần throughput bền vững). Cần lượt chính thức trên dataset đầy đủ, có S3, và với `maximumSize` phù hợp trước khi chốt ADR-003 |
| E3 rate limiting | Có điểm bão hòa của A để đặt tải quá tải: S6 dùng khoảng 1500 và 2000 req/s (1,5× và 2× của 1000) |
| E4 query | Lượt thử chỉ có 33k dòng, chưa phải dataset đầy đủ (khoảng 200k). Seed đầy đủ ước lượng khoảng 8 phút, chấp nhận được, nên **giữ kích thước đầy đủ** cho E4 |
| E5 observability | Thấy được giá trị: số request chờ khóa, connection hoạt động và hit ratio của cache đã giải thích ngay kết quả S2 và E2. Nên có thêm metrics pool (`hikaricp.connections.pending`) trong lượt chính thức |
| E6 replica | Khi đọc, CPU cả máy là giới hạn, nên thêm instance chỉ có ích nếu có thêm core. Trên 4 vCPU dùng chung, cần ghim CPU cẩn thận như kế hoạch mục 10 |
| E7 idempotency | Chưa đo trong lượt thử |

## 7. Đề xuất chốt cho GĐ4

| Mục | Đề xuất | Lý do |
|---|---|---|
| Mức tải S2 | **25 / 50 / 75 / 100 / 150 / 200** booking/s | Bao quanh điểm gãy của A (50–100) và đủ cao để thấy B, C tốt hơn bao nhiêu |
| Bậc S5 | **500 / 750 / 1000 / 1250 / 1500 / 2000 / 2500** req/s, 60 giây mỗi bậc | Bao quanh điểm bão hòa của A (1000) và tìm trần của bản có cache (trên 1500) |
| Mức tải S6 | Khoảng **1500 và 2000** req/s, kèm spike | 1,5× và 2× điểm bão hòa đọc của A |
| Dataset `large` | Giữ mặc định (30 ngày, khoảng 200k dòng) | Seed nhỏ mất khoảng 80 giây; bản đầy đủ khoảng 8 phút mỗi phương án |
| Thứ tự S2 | Mỗi phương án dùng database mới; ghi thứ tự các mức trong báo cáo | `booking_seats` tăng khoảng 15k dòng mỗi lượt 100/s |
| `maximumSize` của cache | Xem lại cho dataset đầy đủ, ít nhất khoảng 2000 cho `theater-schedules` | Tránh cache bỏ bớt key làm hit ratio giảm (mục 5) |

Việc cần sửa trước GĐ4:

1. **Runner không ghi được phiên bản PostgreSQL** (`environment.json` có `"postgres": "not available"`, vì `postgres --version` không có trong PATH trên Kaggle). Nên lấy bằng `SELECT version()` qua `psql`. Người 1 phụ trách.
2. **CPU theo từng bậc của S5:** tách CSV tài nguyên theo mốc thời gian của từng bậc trong script tổng hợp. Người 3 phụ trách.
3. **Giới hạn của k6 ở bậc cao:** ghi CPU của k6 cùng kết quả; nếu k6 gần bão hòa CPU trước API thì ghi nhận là giới hạn của công cụ, không kết luận về API.

## 8. Chưa có trong bản đồ này

So với tiêu chí CP2, lượt thử còn thiếu:

- E4 trên dataset `large` đầy đủ.
- S6 quá tải (script chưa viết).
- S1, S3, S4 chạy thử trên Kaggle.

S1 đã chạy được ở local (CP1) và trong lượt kiểm tra nhanh của notebook matrix (2 VU). Các phần còn lại sẽ được bổ sung trong lượt chạy thử của GĐ3, trước CP3.
