# Bản đồ nút thắt của phương án A

> Sản phẩm của CP2 ([work_plan.md](work_plan.md) GĐ2) · Người 2 · 01/12/2026\
> Trạng thái: **sơ bộ**, từ một lượt chạy thử trên Kaggle. Đủ để chốt mức tải cho GĐ4, chưa phải số liệu chính thức.\
> Số liệu từng lượt: [performance/trial-2026-12-01-a-summary.csv](performance/trial-2026-12-01-a-summary.csv)

## 1. Tóm tắt

| Câu hỏi | Trả lời từ lượt thử |
|---|---|
| A có bán trùng ghế không? | Không. 12/12 lượt: 0 xung đột ghế, 0 lỗi kỹ thuật, 0 deadlock, 0 status ngoài dự kiến |
| Đặt vé trên một suất gãy ở đâu? (S2) | **Giữa 50 và 100 booking/giây.** Ở 100/s, request chờ khóa suất chiếu chiếm hết 10 connection Hikari, p95 POST tăng 8–30 lần so với mức 50/s |
| Đọc gãy ở đâu? (S5) | **Quanh 1000 req/s.** Ổn định ở 500; ở 1000 thì 2/3 lượt đạt, 1 lượt p95 271 ms và thiếu 5,2% request |
| DB có phải nút thắt khi đọc không? | Không. CPU DB tối đa khoảng 18%, không ai chờ khóa, chỉ 2–3 connection hoạt động |

Ý nghĩa cho các thí nghiệm: nút thắt rõ nhất là **khóa cả suất chiếu cộng với connection pool** (E1). Tải đọc không bị chặn ở database, nên E2 (cache) cần được đo chứ không nên mặc định là sẽ nhanh hơn.

## 2. Môi trường và cách chạy

| Mục | Giá trị |
|---|---|
| Ứng dụng | `phase-1-baseline` (`ad9548ad`), tức phương án A |
| Harness | Nhánh `feature/phase2-s2-hot-showtime` (`649c306`), chạy qua `run-matrix.py` |
| Máy | Kaggle CPU: Intel Xeon 2,2 GHz, 4 vCPU (quota 4,0), 32 GB RAM |
| Phần mềm | OpenJDK 21.0.13, k6 2.4.0, PostgreSQL theo gói của phiên (runner chưa ghi được phiên bản, xem mục 6) |
| JVM, pool | `-Xms256m -Xmx768m`, Hikari mặc định 10 connection |
| Vị trí | API, PostgreSQL và k6 cùng chạy trên 4 vCPU đó |
| Notebook | `ohuyhonggg/cinema-phase2-s5-s2-trial` (private), chạy khoảng 38 phút |

| Kịch bản | Cấu hình lượt thử |
|---|---|
| S5 `stress-read.js` | Seed `large` thu nhỏ: 5 ngày, 100 suất, 320 user, 7.539 booking, 33.277 dòng `booking_seats` (29,7% đã hủy), seed mất 79 giây. Các bậc 100/250/500/1000 req/s, 30 giây mỗi bậc, 3 lượt |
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

## 4. S5: stress tải đọc

| Bậc (req/s) | Đạt được | p95 3 lượt (ms) | p99 cao nhất (ms) | Thiếu request | Đạt |
|---|---|---|---|---|---|
| 100 | 99,7–99,9 | 4,9 / 4,7 / 4,7 | 6,1 | ≤ 0,27% | 3/3 |
| 250 | 250,0 | 4,7 / 4,5 / 4,5 | 8,1 | 0% | 3/3 |
| 500 | 500,0 | 7,5 / 6,8 / 5,8 | 21,0 | 0% | 3/3 |
| 1000 | 948–1000 | 55,9 / **271,2** / 33,5 | 420,3 | 0–**5,2%** | 2/3 |

`maxSustainableRate` của từng lượt: 1000 / 500 / 1000.

Đọc kết quả:

- **Điểm bão hòa nằm quanh 1000 req/s.** Ở 500 rất ổn định. Ở 1000 latency đã tăng gấp khoảng 5–40 lần và dao động mạnh giữa các lượt, dấu hiệu của vùng gần bão hòa.
- **Nút thắt không nằm ở DB.** Trong cả lượt chạy, CPU DB tối đa khoảng 18%, 0 request chờ khóa, tối đa 2–3 connection. CPU API tối đa khoảng 50% (tương đương 2 trên 4 core), k6 tối đa khoảng 30%. Hướng đáng nghi là CPU của API (xử lý JSON, filter bảo mật) cộng với việc k6 và API tranh nhau 4 vCPU.
- **Giới hạn của số liệu:** CPU được lấy mẫu cho cả lượt, chưa tách theo bậc. Lượt chính thức cần lọc CSV tài nguyên theo thời gian từng bậc, hoặc dùng metrics của E5.

## 5. Hệ quả cho từng thí nghiệm

| Thí nghiệm | Hệ quả từ bản đồ này |
|---|---|
| E1 tranh ghế | Có cơ sở rõ nhất. A gãy ở 50–100 booking/s vì khóa cả suất và cạn pool, đúng chỗ B và C nhắm tới. Cần đo các mức quanh điểm gãy |
| E2 cache | DB đang nhàn khi đọc, nên cache giảm việc cho DB nhưng có thể không nâng điểm bão hòa nhiều. Kết quả "không cải thiện" vẫn là kết luận hợp lệ (kế hoạch mục 13) |
| E3 rate limiting | Có điểm bão hòa để đặt tải quá tải: S6 dùng khoảng 1500 và 2000 req/s (1,5× và 2× của 1000) |
| E4 query | Lượt thử chỉ có 33k dòng, chưa phải dataset đầy đủ (khoảng 200k). Seed đầy đủ ước lượng khoảng 8 phút, chấp nhận được, nên **giữ kích thước đầy đủ** cho E4 |
| E5 observability | Thấy được giá trị: số request chờ khóa và connection hoạt động đã giải thích ngay kết quả S2. Nên có thêm metrics pool (`hikaricp.connections.pending`) trong lượt chính thức |
| E6 replica | Nếu nút thắt đọc là CPU API thì thêm instance có thể giúp. Nhưng trên 4 vCPU dùng chung, cần ghim CPU cẩn thận như kế hoạch mục 10 |
| E7 idempotency | Chưa đo trong lượt thử |

## 6. Đề xuất chốt cho GĐ4

| Mục | Đề xuất | Lý do |
|---|---|---|
| Mức tải S2 | **25 / 50 / 75 / 100 / 150 / 200** booking/s | Bao quanh điểm gãy của A (50–100) và đủ cao để thấy B, C tốt hơn bao nhiêu |
| Bậc S5 | **500 / 750 / 1000 / 1250 / 1500 / 2000** req/s, 60 giây mỗi bậc | Giới hạn thật quanh 1000; bậc dưới 500 không cho thêm thông tin |
| Mức tải S6 | Khoảng **1500 và 2000** req/s, kèm spike | 1,5× và 2× điểm bão hòa đọc |
| Dataset `large` | Giữ mặc định (30 ngày, khoảng 200k dòng) | Seed nhỏ mất 79 giây; bản đầy đủ khoảng 8 phút mỗi phương án |
| Thứ tự S2 | Mỗi phương án dùng database mới; ghi thứ tự các mức trong báo cáo | `booking_seats` tăng khoảng 15k dòng mỗi lượt 100/s |

Việc cần sửa trước GĐ4:

1. **Runner không ghi được phiên bản PostgreSQL** (`environment.json` có `"postgres": "not available"`, vì `postgres --version` không có trong PATH trên Kaggle). Nên lấy bằng `SELECT version()` qua `psql`. Người 1 phụ trách.
2. **CPU theo từng bậc của S5:** tách CSV tài nguyên theo mốc thời gian của từng bậc trong script tổng hợp. Người 3 phụ trách.

## 7. Chưa có trong bản đồ này

So với tiêu chí CP2, lượt thử còn thiếu:

- E4 trên dataset `large` đầy đủ.
- S6 quá tải (script chưa viết).
- S1, S3, S4 chạy thử trên Kaggle.

S1 đã chạy được ở local (CP1) và trong lượt kiểm tra nhanh của notebook matrix (2 VU). Các phần còn lại sẽ được bổ sung trong lượt chạy thử của GĐ3, trước CP3.
