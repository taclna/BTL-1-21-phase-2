# Tổng hợp kết quả thực nghiệm Pha 2

> Đo ngày 7–9/12/2026 (giờ UTC) trên Kaggle CPU · Kế hoạch: [ke-hoach-thuc-nghiem.md](ke-hoach-thuc-nghiem.md)\
> Số liệu từng lượt, biểu đồ và môi trường: [performance/official-2026-12/](performance/official-2026-12/)

## 1. Tóm tắt

| Thí nghiệm | Kết quả chính so với `phase-1-baseline` | Quyết định |
|---|---|---|
| E1 tranh ghế | Một suất hot chịu khoảng 150 booking/s thay vì 75 | Chọn **B** (khóa chia sẻ), [ADR-002](adr/002-kiem-soat-tranh-ghe.md) |
| E2 cache đọc | Tải đọc bền vững 1000 → 1500 req/s; CPU của DB ở 1000 req/s giảm từ 23,4% xuống 4,6% | Giữ, [ADR-003](adr/003-cache-doc.md) |
| E3 throttling | Khi quá tải, p95 của request được nhận giảm 71–80%, đổi lại số request thành công giảm 21–24% | Giữ, chấp nhận đánh đổi, [ADR-004](adr/004-throttling.md) |
| E4 sửa N+1 | Danh sách booking của khách ở 50 VU: p95 170 → 18 ms. Danh sách của Admin vẫn chậm | Giữ; danh sách Admin cần xử lý thêm |
| E5 metrics | So bật với tắt export metrics trên `phase-2-final`, hai phiên: không đo được overhead vượt nhiễu, cả ở tải thường lẫn gần bão hòa | Giữ metrics bật |
| E6 nhiều instance | `phase-2-final` qua nginx: throughput tối đa 1 → 2 instance tăng khoảng 1,5 lần (1103 → 1640 req/s); S1 qua 2 instance vẫn đúng một booking thắng | Chạy được nhiều instance; Redis chưa đo, [ADR-005](adr/005-mo-rong-ngang.md) |
| E7 idempotency | Không khác biệt rõ ở tải thường; khi suất hot đã bão hòa, số booking/s giảm 5,8% | Giữ vì tính đúng, [ADR-006](adr/006-idempotency-booking.md) |
| **Bản ghép `phase-2-final`** | Tải đọc bền vững **750 → 1500 req/s**; khi quá tải liên tục, số request thành công tăng **60–78%** và p95 giảm 86–89%; suất hot ở 200 booking/s: 134 → 200 booking/s | Đã merge vào `main` |

Không lượt đo nào có deadlock, bán trùng ghế hay lỗi kỹ thuật. Có ba ngoại lệ về check của k6, đều đã giải thích: một check ngoài cửa sổ đo của E5 ([mục 7](#7-e5-overhead-của-metrics)); S1 ở 50 VU khi **bật** throttling nhận một số `429` thay vì `409` ([mục 10](#10-bản-ghép-phase-2-final)); danh sách Admin ở 50 VU vượt ngưỡng p95 500 ms.

Chưa đo: phương án Redis của E6 và một số phần nhỏ khác, xem [mục 11](#11-giới-hạn-và-phần-chưa-đo).

## 2. Cách đo

Mọi số liệu chạy bằng `load-test/run-matrix.py` qua [notebook Kaggle](../../load-test/cinema-kaggle-cpu.ipynb). Với từng tag, script build ứng dụng, tạo lại database, seed dữ liệu rồi gọi `run-baseline.py` để đo.

**Môi trường chung:** Kaggle 4 vCPU, 32 GB RAM; OpenJDK 21.0.13 với `-Xms256m -Xmx768m`; Hikari mặc định 10 connection; k6 2.4.0. API, PostgreSQL và k6 chạy trên cùng máy. PostgreSQL 16.15, riêng phiên `final` là 16.16.

| Thí nghiệm | Tag so với `phase-1-baseline` (`ad9548a`) | Kịch bản và mức tải | CPU | Commit công cụ đo |
|---|---|---|---|---|
| E1, hai phiên A→B→C và C→B→A | `phase-2-share-lock` (`b560444`), `phase-2-seat-lock` (`dde8bd5`) | S1: 10/25/50 VU; S2: 25/50/75/100/150/200 booking/s; S3: 10/25/50 VU; S4: 25/50 VU | Intel Xeon 2,2 GHz | `c086baa` |
| E2 | `phase-2-cache` (`3659720`) | S3: 50 VU; S5: 500–2500 req/s | AMD EPYC 7B12 | `446c711` |
| E3 | `phase-2-ratelimit` (`964581f`) | S6: 1500/2000 req/s; spike 500→2000→500 req/s | Intel Xeon 2,2 GHz | `c086baa` |
| E4 | `phase-2-query` (`1dc8fa8`) | `bookings-read`, `admin-bookings-read`: 10/25/50 VU | Intel Xeon 2,2 GHz | `3759f88` |
| E5 | Không so baseline: `phase-2-final` (`93c2e67`) bật và tắt export metrics | S3: 50 VU; S5: 500–2500 req/s, tắt throttling | Intel Xeon 2,2 GHz | `93c2e67` |
| E5 phiên 2 | Không so baseline: `phase-2-final` bật/tắt export metrics | S5: 500–2500 req/s, tắt throttling, thứ tự bật → tắt → tắt → bật | Intel Xeon 2,2 GHz | `93c2e67` |
| E6 | Không so baseline: `phase-2-final` với 1 và 2 instance qua nginx | S5: 250–2000 req/s, tắt throttling, thứ tự 1 → 2 → 2 → 1; S1 qua 2 instance: 10/25/50 VU | Intel Xeon 2,2 GHz | `d341e86` (nhánh `docs/phase-2-results`) |
| E7 | `phase-2-idempotency` (`87960fe`) | S2: 25/50/75/100 booking/s; S3: 50 VU | Intel Xeon 2,2 GHz | `9986565` |
| Final | `phase-2-final` (`93c2e67`) | S3: 10/25/50 VU; S5: 500–2500 req/s; S6: 1500/2000 req/s và spike | Intel Xeon 2,2 GHz | `93c2e67` |
| Final bổ sung | `phase-2-final` (`93c2e67`) | S1: 10/25/50 VU (tắt và bật throttling); S2: 25–200 booking/s; S4: 25/50 VU; danh sách booking: 10/25/50 VU; tắt throttling trừ một lượt S1 | AMD EPYC 7B12 | `93c2e67` |

S5, S6, E6 và hai kịch bản của E4 dùng dataset `large`: 600 suất, 45.372 booking, khoảng 201.000 dòng `booking_seats` (30% đã hủy).

**Cách đọc số liệu:**

- Mỗi mức đo 3 lượt. Bảng ghi **trung vị**, trong ngoặc là min–max.
- Chỉ kết luận "tốt hơn" hoặc "kém hơn" khi chênh lệch trung vị lớn hơn khoảng min–max của cả hai bên ([kế hoạch mục 13](ke-hoach-thuc-nghiem.md#13-tiêu-chí-kết-luận-chung)).
- **Chỉ so với baseline trong cùng phiên.** Mỗi phiên là một máy Kaggle khác nhau. Ví dụ, baseline chịu 1000 req/s trong phiên E2 nhưng chỉ 750 req/s trong phiên `final`.
- "Bền vững" nghĩa là p95 GET < 500 ms, p95 POST < 1000 ms, lỗi kỹ thuật < 1% và thiếu dưới 1% số request cần gửi.
- CPU là phần trăm của cả 4 vCPU.

## 3. E1: tranh ghế

A là `FOR UPDATE` trên suất chiếu, B là `FOR SHARE` cộng unique index, C là B cộng advisory lock từng ghế. Mỗi ô ghi hai phiên, theo thứ tự A→B→C / C→B→A.

### S2: đặt vé trên một suất hot

| Tải (booking/s) | A: POST p95 (ms) | B: POST p95 (ms) | C: POST p95 (ms) | Số lượt bền vững A | B | C |
|---|---|---|---|---|---|---|
| 50 | 17 / 17 | 12 / 17 | 17 / 20 | 3/3 · 3/3 | 3/3 · 3/3 | 3/3 · 3/3 |
| 75 | 271 / 188 | 17 / 26 | 19 / 19 | 2/3 · 3/3 | 3/3 · 3/3 | 3/3 · 3/3 |
| 100 | 2479 / 2639 | 16 / 26 | 21 / 20 | 0/3 · 0/3 | 3/3 · 3/3 | 3/3 · 3/3 |
| 150 | 2797 / 3019 | 25 / 58 | 118 / 56 | 0/3 · 0/3 | 3/3 · 2/3 | 3/3 · 3/3 |
| 200 | 3147 / 2921 | 1225 / 1774 | 1756 / 1811 | 0/3 · 0/3 | 0/3 · 0/3 | 0/3 · 0/3 |

Khi gửi 200 booking/s, A chỉ hoàn thành 72 / 81 booking/s, B đạt 193 / 181 và C đạt 182 / 176.

![S2: số booking thành công mỗi giây, phiên A→B→C](performance/official-2026-12/e1-s2-bookings-per-s.png)

### S4 và S3

| Kịch bản | Chỉ số | A | B | C |
|---|---|---|---|---|
| S4 đặt nhiều ghế chồng nhau, 50 VU | POST p95 (ms) | 207 / 245 | 70 / 71 | 52 / 59 |
| S3 tải hỗn hợp, 50 VU | GET p95 (ms) | 19,5 / 17,5 | 27,3 / 21,4 | 11,6 / 15,9 |
| S3 tải hỗn hợp, 50 VU | POST p95 (ms) | 44,6 / 35,1 | 44,6 / 32,7 | 23,0 / 30,7 |

### Đối chiếu giả thuyết

| # | Kết quả |
|---|---|
| H0 tính đúng | **Đạt theo bộ đếm k6:** mỗi lượt S1 có đúng một booking thắng, các request còn lại nhận 409. Chưa chạy `verify-contention.sql` trên database sau các lượt này |
| H1 A bị chặn bởi khóa suất | **Đúng.** A dừng quanh 72–86 booking/s. Từ 75 booking/s, số request chờ khóa lên tới 9 trong pool 10 connection. Ngưỡng này thấp hơn ước lượng ban đầu (200–300) |
| H2 B, C có throughput cao hơn | **Đúng.** Mức bền vững khoảng gấp đôi A |
| H3 chờ khóa làm chậm GET ở tải hỗn hợp | **Không kết luận được.** Ở 50 VU, C giảm GET p95 rõ rệt trong một phiên, còn B không giảm |
| H4 không deadlock | **Đúng.** 0 deadlock trong mọi lượt S4 |

**Kết luận: chọn B.** B và C gần ngang nhau ở S2, và quy tắc đã định là ưu tiên phương án đơn giản hơn. Đánh đổi:

- C tốt hơn B ở S4 (p95 52–59 ms so với 70–71 ms).
- Ở S3 50 VU, GET p95 của B kém A rõ trong một phiên (17,5 → 21,4 ms). Bản ghép có cache không còn hiện tượng này ([mục 10](#10-bản-ghép-phase-2-final)).

## 4. E2: cache đọc

S5, seed `large`. Ba cặp cột đều theo thứ tự baseline → cache.

| Bậc (req/s) | Đạt được (req/s) | p95 (ms) | CPU của DB | Số lượt bền vững |
|---|---|---|---|---|
| 500 | 500 → 500 | 6,8 → 4,0 | 12,7% → 2,7% | 3/3 → 3/3 |
| 750 | 750 → 750 | 11,2 → 4,2 | 17,9% → 3,7% | 3/3 → 3/3 |
| 1000 | 996 → 1000 | 77,7 → 5,5 | 23,4% → 4,6% | 2/3 → 3/3 |
| 1250 | 1128 → 1250 | 506 → 7,5 | 25,2% → 5,4% | 0/3 → 3/3 |
| 1500 | 1110 → 1496 | 841 → 17,8 | 25,1% → 6,3% | 0/3 → 2/3 |
| 2000 | 1138 → 1925 | 844 → 59,4 | 25,2% → 7,8% | 0/3 → 0/3 |
| 2500 | 1104 → 1993 | 881 → 91,0 | 25,2% → 8,1% | 0/3 → 0/3 |

![S5 của E2 theo từng bậc tải](performance/official-2026-12/e2-s5-stages.png)

- **Tải bền vững tối đa:** 1000 (750–1000) → 1500 (1250–1500) req/s.
- **Hit ratio:** khoảng 97% cho `theater-schedules` và `theater-showtimes`.
- **Ở tải thường cache giúp ít:** S3 ở 50 VU tăng từ 467 lên 474 req/s; GET p95 và POST p95 không khác biệt rõ.
- **Từ 2000 req/s,** cả máy đã dùng khoảng 94% CPU, riêng k6 khoảng 45%. Không coi đây là giới hạn của API.

**Kết luận: giữ.** Giả thuyết đúng: cache tăng tải đọc bền vững và giảm CPU của DB.

Cache cũng có mặt trái: dữ liệu có thể cũ khi chạy nhiều instance, tối đa bằng TTL 60 giây. Phần này thuộc E6, chưa đo.

## 5. E3: throttling

Throttling theo số request đang xử lý: tối đa 32 request đồng thời, chờ tối đa 50 ms rồi trả 429 ([ADR-004](adr/004-throttling.md)). S6 trên seed `large`.

| Tải | Bản | Request thành công/s | p95 request được nhận (ms) | Bị từ chối (429) |
|---|---|---|---|---|
| 1500 req/s | Baseline | 888 (851–906) | 1180 (1175–1311) | 0% |
| | E3 | 697 (696–713) | 237 (224–237) | 43% |
| 2000 req/s | Baseline | 891 (881–922) | 1176 (1164–1207) | 0% |
| | E3 | 674 (634–690) | 342 (334–363) | 46% |
| Spike 500→2000 | Baseline | 769 (733–789) | 928 (921–963) | 0% |
| | E3 | 690 (574–697) | 138 (133–177) | 42% |

- **p95 giảm 71–80%** khi quá tải liên tục và 85% trong lúc spike.
- **Số request thành công giảm 21–24%** khi quá tải liên tục. Trong lúc spike, chênh lệch chưa đủ rõ để kết luận.
- **Hồi phục sau spike** mất 20 giây (10–90) ở baseline và 10 giây (10–20) ở E3, không khác biệt rõ.
- k6 không gửi đủ tải mục tiêu: baseline thiếu 41–55% số request, E3 thiếu 19–37%. Vì vậy hai bản không nhận đúng cùng một lượng request.

**Đối chiếu giả thuyết:** đúng về p95, **sai về số request thành công**. Baseline không sụt số request thành công khi quá tải, chỉ chậm đi nhiều và vẫn không có lỗi 5xx hay timeout.

**Kết luận: giữ, chấp nhận đánh đổi.** Throttling đổi một phần request lấy thời gian phản hồi ổn định. Khi ghép với cache, tỷ lệ bị từ chối giảm nhiều (mục 8).

## 6. E4: sửa N+1 của danh sách booking

| Danh sách | VU | p95 (ms): baseline → E4 | Throughput (req/s): baseline → E4 | Kết luận về p95 |
|---|---|---|---|---|
| Của khách, `GET /bookings` | 10 | 17,9 → 8,4 | 87 → 93 | Tốt hơn |
| | 25 | 28,6 → 10,3 | 214 → 232 | Tốt hơn |
| | 50 | 170 → 17,9 | 262 → 455 | Tốt hơn |
| Của Admin, `GET /admin/bookings` | 10 | 149 → 110 | 52 → 58 | Không khác biệt rõ |
| | 25 | 430 → 493 | 53 → 63 | Không khác biệt rõ |
| | 50 | 960 → 1432 | 55 → 64 | **Kém hơn** |

![GET p95 của danh sách booking của khách](performance/official-2026-12/e4-read-p95.png)

- **Danh sách của khách** cải thiện rõ ở mọi mức tải; throughput ở 50 VU tăng 74%.
- **Danh sách của Admin vẫn chậm.** Ở 50 VU, cả hai bản vượt ngưỡng p95 500 ms trong cả 3 lượt. Ở 25 VU, mỗi bản vượt ngưỡng 1 lượt.
- CPU của DB ở danh sách Admin là 72–86%, nên sửa N+1 không chạm tới nút thắt. Nhiều khả năng do thiếu index cho `ORDER BY created_at DESC, id DESC` trên `bookings`. Nguyên nhân này **chưa được xác nhận** bằng `EXPLAIN` trên dataset lớn.

**Kết luận: giữ.** Thay đổi nhỏ, không thêm migration. Giả thuyết "p95 tăng theo số booking của user" chưa được kiểm chứng trực tiếp: từ khi có phân trang, số query của N+1 phụ thuộc vào kích thước trang, và phép đo này không thay đổi số booking mỗi user.

## 7. E5: overhead của metrics

So `phase-2-final` với chính nó: lượt **bật** giữ cấu hình của tag, lượt **tắt** đặt `MANAGEMENT_PROMETHEUS_METRICS_EXPORT_ENABLED=false`. Lượt bật được runner lấy mẫu `/actuator/prometheus` mỗi 5 giây như mọi lượt đo khác; lượt tắt không lấy mẫu vì endpoint không còn. Micrometer vẫn ghi metric vào registry trong bộ nhớ ở cả hai lượt, nên phép đo này tách được chi phí của registry Prometheus và việc scrape, không phải của toàn bộ việc đo đạc. Có hai phiên, cùng tag và cùng dataset.

**Phiên 1, S3 ở 50 VU** (thứ tự bật → tắt):

| Chỉ số | Bật | Tắt | Kết luận |
|---|---|---|---|
| Throughput (req/s) | 476,5 (471,5–477,0) | 476,7 (472,6–477,0) | Không khác biệt rõ |
| GET p95 (ms) | 4,74 (4,57–7,02) | 4,69 (4,66–6,53) | Không khác biệt rõ |
| POST p95 (ms) | 15,6 (15,1–25,4) | 15,2 (15,0–23,5) | Không khác biệt rõ |

**S5, throttling tắt** (p95 GET tính bằng ms; số sau dấu `·` là số lượt bền vững trên 3). Phiên 1 chạy tắt → bật. Phiên 2 chạy bật → tắt → tắt → bật để lệch theo thời gian chia đều cho hai bên.

| Bậc (req/s) | Phiên 1: tắt | Phiên 1: bật | Phiên 2: bật (1) | Phiên 2: tắt (2) | Phiên 2: tắt (3) | Phiên 2: bật (4) |
|---|---|---|---|---|---|---|
| 1000 | 7,5 · 3/3 | 11,4 · 3/3 | 8,4 · 3/3 | 12,0 · 3/3 | 10,1 · 2/3 | 16,4 · 1/3 |
| 1250 | 17,9 · 3/3 | 28,4 · 2/3 | 18,0 · 3/3 | 34,1 · 2/3 | 27,6 · 2/3 | 27,2 · 2/3 |
| 1500 | 36,6 · 2/3 | 52,7 · 1/3 | 39,6 · 1/3 | 65,2 · 0/3 | 44,0 · 1/3 | 48,5 · 0/3 |
| Tối đa đạt được ở 2500 | 1710 | 1668 | 1815 | 1612 | 1672 | 1697 |

- **Ở tải thường không thấy overhead.** S3 50 VU chênh dưới 0,1% về throughput; p95 chênh nằm trong nhiễu.
- **Gần bão hòa, chênh lệch đi theo thứ tự chạy chứ không theo metrics.** Ở phiên 1, lượt chạy sau (bật) chậm hơn rõ: p95 ở 1250 req/s tăng 58%. Ở phiên 2, lượt **bật chạy đầu tiên là nhanh nhất** (18,0 ms) còn lượt bật chạy cuối ngang hai lượt tắt ở giữa (27,2 so với 34,1 và 27,6 ms). Trung bình theo thứ tự ABBA ở 1250 req/s: bật 22,6 ms, tắt 30,9 ms.
- Trong cả hai phiên, các lượt sau đều chậm hơn lượt đầu, kể cả CPU của PostgreSQL dù metrics không gửi thêm query nào. Nghĩa là máy Kaggle chậm dần theo thời gian, và đó là nguồn chênh lệch chính.
- Lượt 1 của S3 bật ở phiên 1 có 1 check status sai trên 76.025 request, nằm ngoài cửa sổ đo; mọi check trong cửa sổ đo đều đạt. `api.log` không có lỗi.

**Kết luận: giữ metrics bật.** Không đo được overhead vượt nhiễu ở cả tải thường lẫn gần bão hòa, nên chưa cần giảm số nhãn. Chênh 58% ở phiên 1 là do thứ tự chạy, không phải do metrics. Phép đo cho thấy độ nhạy: với 3 lượt mỗi bên trên máy này, chỉ phát hiện được chênh lệch lớn hơn khoảng 20–30% ở gần bão hòa; overhead nhỏ hơn mức đó không loại trừ được.

**Minh chứng dashboard local S6 (15/12/2026):** tải mục tiêu 200 → 2.000 → 200 req/s qua hai API; lượt minh chứng tắt cache/throttling và giữ Prometheus bật, đạt 1.179,0 req/s trong spike; p95 phía k6 là 29,4 → 768,9 → 6,8 ms, tải thiếu 41,05%, không có `429` hoặc lỗi kỹ thuật. [Dashboard bốn panel, bảng đối chứng cấu hình và số liệu](performance/local-e5-grafana-2026-12/spike.md) cho thấy độ trễ/CPU tăng rồi hồi phục, `5xx` bằng 0%. Kiểm tra lại cho thấy cấu hình và trạng thái khởi động API ảnh hưởng lớn tới p95: bật cache/throttling cho 5,2 ms khi đã ổn định và 164,3 ms sau khởi động lại. Vì vậy số 4,3 ms của lượt trước không dùng so trực tiếp với 664,9 ms của ngày 10/12. Đây là kiểm chứng quan sát, tách khỏi phép so overhead bật/tắt metrics ở trên.

**Minh chứng dashboard local Booking (16/12/2026):** chạy 9 lượt tranh một ghế với 10 VU qua hai API sau nginx, cache/throttling bật; mỗi lượt đạt 1 booking thành công và 9 xung đột `409`. Tổng k6 và hiệu counter cùng khớp 9/81, DB xác nhận mỗi ghế chỉ có một booking đang giữ; không có `429` hoặc lỗi kỹ thuật. [Ảnh ghép hai panel, cấu hình và kết quả đối chiếu](performance/local-e5-grafana-2026-12/README.md).

## 8. E6: nhiều instance

`phase-2-final` chạy S5 (throttling tắt) qua nginx với 1 và 2 instance, thứ tự 1 → 2 → 2 → 1. Cấu hình 1 instance cũng đi qua nginx để overhead của proxy như nhau. Mỗi tiến trình được ghim CPU bằng `taskset`:

| CPU logic | 1 instance | 2 instance |
|---|---|---|
| 0 | API 1 | API 1 |
| 1 | trống | API 2 |
| 2 | PostgreSQL, k6 | PostgreSQL, k6 |
| 3 | nginx, k6 | nginx, k6 |

`lscpu` cho thấy 4 vCPU chỉ là **2 core vật lý**: CPU 0 và 2 chung core 0, CPU 1 và 3 chung core 1. Vì vậy API 1 dùng chung core vật lý với PostgreSQL, API 2 dùng chung với nginx, và k6 chạy trên cả hai. Mỗi API chỉ thấy 1 CPU nên JVM chọn Serial GC; Hikari 10 connection mỗi instance, nên 2 instance có 20 connection. nginx chia đều: trong lượt 2 instance đầu tiên, metric của API 1 ghi khoảng 230.000 request trên 453.000 request k6 gửi (51%).

| Bậc (req/s) | p95 (ms): 1 instance, lượt 1 / 4 | p95 (ms): 2 instance, lượt 2 / 3 | Lượt bền vững: 1 instance | Lượt bền vững: 2 instance |
|---|---|---|---|---|
| 750 | 9,0 / 29,4 | 7,7 / 17,6 | 3/3, 2/3 | 3/3, 3/3 |
| 1000 | 42,2 / 291 | 28,8 / 38,5 | 3/3, 1/3 | 1/3, 2/3 |
| 1250 | 841 / 1413 | 43,9 / 65,8 | 0/3, 0/3 | 3/3, 1/3 |
| 1500 | 1190 / 1291 | 83,2 / 191 | 0/3, 0/3 | 0/3, 1/3 |
| Tối đa đạt được ở 2000 (req/s) | 1131 / 1076 | 1693 / 1588 | | |
| CPU của API ở 2000 (% máy) | 24,9 / 25,0 | 42,5 / 43,9 | | |

![E6: throughput và p95 theo số instance](performance/official-2026-12/e6-s5-instances.png)

- **Throughput tối đa tăng khoảng 1,5 lần** (trung bình 1103 → 1640 req/s), thấp hơn giả thuyết 1,6–1,9 lần.
- **Một instance bão hòa ở khoảng 1000–1200 req/s**, khi CPU của nó chạm đúng 1 vCPU (25% máy). Ở 1250 req/s, p95 của 1 instance là 841–1413 ms, còn 2 instance là 44–66 ms.
- **Chưa đạt tuyến tính vì phần cứng, chưa chắc vì ứng dụng.** API 2 chỉ là luồng thứ hai của core vật lý mà nginx và k6 cũng dùng. Ở 2000 req/s, k6 dùng khoảng 35% máy, PostgreSQL 6–7% và nginx không được đo, trên hai CPU logic chỉ có 50% máy. Nên giới hạn có thể nằm ở công cụ đo hoặc ở core dùng chung, không riêng ở API.
- Ở 1000 req/s, lượt bền vững của 2 instance thấp (1/3, 2/3) dù p95 chỉ 29–39 ms: lượt không đạt vì thiếu hơn 1% số request cần gửi, không phải vì p95.
- Hai lượt cùng cấu hình lệch nhau nhiều (ví dụ p95 ở 1000 req/s của 1 instance là 42 và 291 ms). Lượt chạy sau đều chậm hơn, giống E5.

**S1 qua nginx với 2 instance** (10/25/50 VU, mỗi mức 3 lượt, throttling tắt): mọi lượt có đúng một booking thắng, các request còn lại nhận `409`, 0 deadlock, 0 lỗi kỹ thuật. Log của cả hai instance có dòng `duplicate key ... uq_active_showtime_seat` (124 và 122 dòng); đây là đường bình thường của phương án B, bản một instance cũng có (246 dòng ở `final-extra`), và được trả về `409`.

**Kết luận:** kiến trúc chạy được nhiều instance sau load balancer mà không mất tính đúng, và throughput có tăng khi thêm instance. Hệ số 1,5 lần chỉ đúng cho máy 2 core vật lý này. Chưa đo: phương án Redis dùng chung, cửa sổ dữ liệu cũ của Caffeine giữa hai instance, và throttling tính theo từng instance (32 mỗi instance). Xem [ADR-005](adr/005-mo-rong-ngang.md).

## 9. E7: idempotency

| Kịch bản | Tải | Booking/s: baseline → E7 | POST p95 (ms): baseline → E7 | Kết luận |
|---|---|---|---|---|
| S2 | 25 booking/s | 25 → 25 | 12,8 → 14,1 | Không khác biệt rõ |
| S2 | 50 booking/s | 50 → 50 | 11,9 → 14,8 | Không khác biệt rõ |
| S2 | 75 booking/s | 75 → 75 | 14,2 → 18,7 | Không khác biệt rõ |
| S2 | 100 booking/s | 96,2 → 90,7 | 1699 → 1916 | **Kém hơn** |
| S3 | 50 VU | — | 25,9 → 29,7 | Không khác biệt rõ |

- Ở 100 booking/s, khóa suất chiếu của A đã bão hòa, nên thao tác thêm của E7 làm giảm 5,8% số booking/s.
- **Nhiều instance:** chạy `load-test/local/verify-e7-multi-instance.ps1` trên bản ghép ở máy local, 10 request đồng thời cùng key qua 2 API cho một `201`, chín `200` có `Idempotency-Replayed: true` và đúng một booking.
- Chưa đo lượt retry dưới tải (gửi lại mỗi request một lần với cùng key).

**Kết luận: giữ.** Idempotency bảo vệ tính đúng khi client gửi lại request; overhead là đánh đổi đã chấp nhận trong ADR-006.

## 10. Bản ghép `phase-2-final`

Gồm E1-B, E2, E3, E4 và E7. Phiên chính có 42 lượt, đều hoàn tất và đạt kiểm tra tính đúng. Throttling **bật** ở S3 và S6, **tắt** ở S5 (`CINEMA_RATELIMIT_ENABLED=false`) vì script S5 tính 429 là status sai.

### S3: tải hỗn hợp

| VU | Throughput (req/s) | GET p95 (ms) | POST p95 (ms) | CPU của DB |
|---|---|---|---|---|
| 10 | 93,6 → 95,6 | 10,0 → 4,4 | 17,9 → 14,0 (không khác biệt rõ) | 3,2% → 1,4% |
| 25 | 235,8 → 239,9 | 9,1 → 3,8 | 15,3 → 12,1 | 7,7% → 3,2% |
| 50 | 464,1 → 478,3 | 12,4 → 4,2 | 21,9 → 14,3 | 15,7% → 6,8% |

Throughput chỉ tăng 2–3% vì mỗi VU nghỉ 100 ms giữa các request. Cải thiện chính là độ trễ.

### S5: tải đọc tăng dần, throttling tắt

| Bậc (req/s) | Đạt được (req/s) | p95 (ms) | CPU của DB | Số lượt bền vững |
|---|---|---|---|---|
| 500 | 500 → 500 | 8,6 → 3,7 | 13,2% → 2,1% | 3/3 → 3/3 |
| 750 | 750 → 750 | 23,6 → 4,3 | 20,7% → 3,1% | 3/3 → 3/3 |
| 1000 | 910 → 998 | 538 → 9,7 | 25,6% → 3,9% | 0/3 → 3/3 |
| 1250 | 912 → 1249 | 988 → 12,9 | 25,6% → 4,5% | 0/3 → 3/3 |
| 1500 | 931 → 1493 | 1032 → 33,6 | 26,1% → 5,5% | 0/3 → 3/3 |
| 2000 | 888 → 1781 | 1045 → 77,6 | 24,8% → 6,7% | 0/3 → 0/3 |
| 2500 | 898 → 1791 | 1082 → 103 | 25,7% → 6,8% | 0/3 → 0/3 |

![S5 của bản ghép theo từng bậc tải](performance/official-2026-12/final-s5-stages.png)

Tải đọc bền vững tăng gấp đôi, **750 → 1500 req/s**, giống nhau ở cả 3 lượt. Từ 2000 req/s, cả máy dùng khoảng 94% CPU, riêng k6 khoảng 43%, nên chưa kết luận được trần của API. Vì throttling tắt, 1500 req/s không phải công suất của cấu hình mặc định.

### S6: quá tải, throttling bật

| Tải | Bản | Tải thực nhận (req/s) | Request thành công/s | p95 request được nhận (ms) | Bị từ chối (429) |
|---|---|---|---|---|---|
| 1500 req/s | Baseline | 826 | 826 (733–829) | 1246 (1198–1285) | 0% |
| | Final | 1421 | 1319 (1251–1384) | 135 (104–141) | 7% |
| 2000 req/s | Baseline | 814 | 814 (805–827) | 1237 (1186–1301) | 0% |
| | Final | 1782 | 1446 (1312–1449) | 179 (176–194) | 19% |
| Spike 500→2000 | Baseline | 833 | 833 (830–854) | 845 (823–877) | 0% |
| | Final | 1729 | 1266 (1183–1288) | 95 (93–96) | 27% |

![S6: số request thành công mỗi giây](performance/official-2026-12/final-s6-goodput.png)

- **Số request thành công tăng 60%, 78% và 52%** ở ba dạng tải, trong khi E3 đo riêng làm giảm 21–24%. Giải thích hợp lý nhất là cache rút ngắn thời gian giữ lượt xử lý (permit) của throttling, nhưng chưa có phép đo E2 + E3 riêng để xác nhận.
- **Hồi phục sau spike** không khác biệt rõ: 100 giây (10–120) → 90 giây (10–90). Baseline hồi phục ở 2/3 lượt, bản ghép 3/3.

### Đo bổ sung: S1, S2, S4 và danh sách booking

Một phiên riêng (`final-extra`, máy AMD EPYC 7B12) so baseline với bản ghép trên các kịch bản của E1 và E4. Các script này tính `429` là status sai, nên throttling **tắt**, trừ một lượt S1 có bật.

**S2, đặt vé trên một suất hot:**

| Tốc độ yêu cầu | Booking/s đạt: baseline → final | POST p95 (ms) | Kết luận về p95 |
|---|---|---|---|
| 25–75 booking/s | Đạt đủ ở cả hai | 9,3–9,9 → 10,4–11,3 | **Kém hơn** 1–1,4 ms |
| 100 booking/s | 100 → 100 | 10,5 → 10,6 | Không khác biệt rõ |
| 150 booking/s | 131 → 150 | 1757 → 12,2 | Tốt hơn |
| 200 booking/s | 134 → 200 | 1796 → 16,5 | Tốt hơn |

![S2 của bản ghép: số booking thành công mỗi giây](performance/official-2026-12/final-s2-bookings-per-s.png)

Baseline bão hòa ở khoảng 130 booking/s, thiếu 12% và 33% tải ở 150 và 200 booking/s; bản ghép đạt đủ 200 booking/s ở cả 3 lượt. Ở tải thấp, POST chậm hơn khoảng 1 ms, khớp với overhead của E7. Con số trần khác với phiên E1 (75 và 150 booking/s) vì đây là máy khác; chỉ so trong cùng phiên.

**S4, S1 và danh sách booking:**

| Kịch bản | Mức tải | Chỉ số | Baseline → final | Kết luận |
|---|---|---|---|---|
| S4 nhiều ghế chồng nhau | 25 VU | POST p95 (ms) | 28,2 → 25,5 | Không khác biệt rõ |
| | 50 VU | POST p95 (ms) | 96,3 → 31,4 | Tốt hơn |
| | 50 VU | Booking thành công/s | 67,3 → 89,2 | Tốt hơn |
| S1 tranh một ghế | 50 VU | Throughput (req/s) | 129 → 163 | Tốt hơn; ở 10 và 25 VU không khác biệt rõ |
| Danh sách của khách | 10 / 25 / 50 VU | GET p95 (ms) | 15,1 / 18,4 / 87,2 → 7,7 / 8,3 / 10,9 | Tốt hơn ở mọi mức |
| Danh sách của Admin | 10 / 25 VU | GET p95 (ms) | 45,2 / 244 → 40,0 / 183 | Tốt hơn |
| | 50 VU | GET p95 (ms) | 491 → 718 | **Kém hơn**; vượt ngưỡng 500 ms ở cả 3 lượt |

Mọi lượt S1 khi tắt throttling có đúng một booking thắng, các request còn lại nhận `409`. Danh sách Admin giống E4: bản ghép chịu nhiều request/s hơn (94 → 111 req/s ở 50 VU) nhưng p95 tăng, nên vẫn cần index cho thứ tự sắp xếp.

**S1 khi bật throttling:** ở 10 và 25 VU không có gì khác. Ở 50 VU, 2/3 lượt có request nhận `429` thay vì `409`: lượt 1 có 1 `201`, 45 `409` và 4 `429`; lượt 2 có 1 `201`, 48 `409` và 1 `429`. Vẫn đúng một booking thắng, không bán trùng ghế. Đây là hành vi đã chọn ở ADR-004 (32 request đồng thời, chờ tối đa 50 ms): khi 50 người bấm cùng lúc, một số người nhận "thử lại sau" thay vì "ghế đã có người đặt". Client cần xử lý `429` như một lỗi tạm thời.

## 11. Giới hạn và phần chưa đo

| Phần | Tình trạng |
|---|---|
| E5 overhead | Với 3 lượt mỗi bên, chỉ phát hiện được chênh lệch lớn hơn khoảng 20–30% ở gần bão hòa. Lượt tắt không kiểm tra lại rằng `/actuator/prometheus` đã mất |
| Dùng metrics để giải thích E1–E4 | Mẫu Prometheus nằm trong file ZIP nhưng chưa được phân tích; các kết luận hiện chỉ dựa trên số liệu k6 và CPU |
| E6 nhiều replica | Mới đo 1 và 2 instance với Caffeine trên máy 2 core vật lý. Chưa đo Redis dùng chung, cửa sổ dữ liệu cũ giữa hai instance, CPU của nginx; công cụ đo dùng chung core với API. Runner nhiều instance đang ở nhánh `docs/phase-2-results`, chưa vào `main` |
| S3 ở 100 VU | Chưa đo. Runner và seed giới hạn 50 VU |
| `verify-contention.sql` | Chưa chạy sau các lượt S1 chính thức |
| Retry dưới tải của E7 | Chưa đo |
| Index cho danh sách Admin | Chưa chạy `EXPLAIN` trên dataset lớn, chưa thêm index |
| Giới hạn 32 request của E3 | Chọn từ lượt thử của bản chưa có cache, chưa chỉnh lại cho bản ghép |

API, PostgreSQL và k6 dùng chung 4 vCPU, nên số tuyệt đối chỉ đúng với môi trường này và không suy ra công suất production.

## 12. Bằng chứng

Trong [performance/official-2026-12/](performance/official-2026-12/), `<tên>` là `e1`, `e1-reverse`, `e2`, `e3`, `e4`, `e5`, `e5-s5`, `e6`, `e7`, `final` hoặc `final-extra`:

| File | Nội dung |
|---|---|
| `<tên>-runs.csv` | Số liệu từng lượt |
| `<tên>-comparison.csv` | So với baseline cùng phiên, kèm kết luận tự động của `summarize.py`. E5 và E6 không có file này vì không so với baseline. Cột `metrics_export` (E5), `instances` (E6) và `rate_limit` (`final-extra`, trạng thái throttling) ghi cấu hình của từng lượt |
| `e2-stages.csv`, `e5-stages.csv`, `e5-s5-stages.csv`, `e6-stages.csv`, `final-stages.csv` | Từng bậc tải của S5 |
| `e3-windows.csv`, `final-windows.csv` | Từng cửa sổ thời gian của S6 |
| [`evidence.json`](performance/official-2026-12/evidence.json) | Môi trường, commit của từng phiên, topology CPU của E6 và SHA-256 của file ZIP gốc |

File ZIP chứa dữ liệu k6 thô nặng 129 MB – 1,2 GB mỗi phiên, vượt giới hạn file của GitHub, nên không commit. Bản gốc nằm ở Output của các notebook Kaggle `cinema-phase2-<tên>-official` (private).
