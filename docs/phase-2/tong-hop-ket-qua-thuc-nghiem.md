# Tổng hợp kết quả thực nghiệm Pha 2

> Đo ngày 7–8/12/2026 (giờ UTC) trên Kaggle CPU · Kế hoạch: [ke-hoach-thuc-nghiem.md](ke-hoach-thuc-nghiem.md)
> Số liệu từng lượt, biểu đồ và môi trường: [performance/official-2026-12/](performance/official-2026-12/)

## 1. Tóm tắt

| Thí nghiệm                           | Kết quả chính so với `phase-1-baseline`                                                                                                       | Quyết định                                                                |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| E1 tranh ghế                          | Một suất hot chịu khoảng 150 booking/s thay vì 75                                                                                              | Chọn **B** (khóa chia sẻ), [ADR-002](adr/002-kiem-soat-tranh-ghe.md) |
| E2 cache đọc                         | Tải đọc bền vững 1000 → 1500 req/s; CPU của DB ở 1000 req/s giảm từ 23,4% xuống 4,6%                                                     | Giữ, [ADR-003](adr/003-cache-doc.md)                                         |
| E3 rate limiting                       | Khi quá tải, p95 của request được nhận giảm 71–80%, đổi lại số request thành công giảm 21–24%                                      | Giữ, chấp nhận đánh đổi, [ADR-004](adr/004-rate-limiting.md)           |
| E4 sửa N+1                            | Danh sách booking của khách ở 50 VU: p95 170 → 18 ms. Danh sách của Admin vẫn chậm                                                         | Giữ; danh sách Admin cần xử lý thêm                                    |
| E7 idempotency                         | Không khác biệt rõ ở tải thường; khi suất hot đã bão hòa, số booking/s giảm 5,8%                                                     | Giữ vì tính đúng, [ADR-006](adr/006-idempotency-booking.md)              |
| **Bản ghép `phase-2-final`** | Tải đọc bền vững **750 → 1500 req/s**; khi quá tải liên tục, số request thành công tăng **60–78%** và p95 giảm 86–89% | Đã merge vào `main`                                                     |

Không lượt đo nào có lỗi kỹ thuật, deadlock hay vi phạm tính đúng theo bộ đếm của k6 và PostgreSQL.

Chưa đo: overhead của E5, nhiều replica (E6) và một số phần nhỏ khác, xem [mục 9](#9-giới-hạn-và-phần-chưa-đo).

## 2. Cách đo

Mọi số liệu chạy bằng `load-test/run-matrix.py` qua [notebook Kaggle](../../load-test/cinema-kaggle-cpu.ipynb). Với từng tag, script build ứng dụng, tạo lại database, seed dữ liệu rồi gọi `run-baseline.py` để đo.

**Môi trường chung:** Kaggle 4 vCPU, 32 GB RAM; OpenJDK 21.0.13 với `-Xms256m -Xmx768m`; Hikari mặc định 10 connection; k6 2.4.0. API, PostgreSQL và k6 chạy trên cùng máy. PostgreSQL 16.15, riêng phiên `final` là 16.16.

| Thí nghiệm                       | Tag so với `phase-1-baseline` (`ad9548a`)                            | Kịch bản và mức tải                                                           | CPU                | Commit công cụ đo |
| ---------------------------------- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- | ------------------ | -------------------- |
| E1, hai phiên A→B→C và C→B→A | `phase-2-share-lock` (`b560444`), `phase-2-seat-lock` (`dde8bd5`) | S1: 10/25/50 VU; S2: 25/50/75/100/150/200 booking/s; S3: 10/25/50 VU; S4: 25/50 VU | Intel Xeon 2,2 GHz | `c086baa`          |
| E2                                 | `phase-2-cache` (`3659720`)                                           | S3: 50 VU; S5: 500–2500 req/s                                                     | AMD EPYC 7B12      | `446c711`          |
| E3                                 | `phase-2-ratelimit` (`964581f`)                                       | S6: 1500/2000 req/s; spike 500→2000→500 req/s                                    | Intel Xeon 2,2 GHz | `c086baa`          |
| E4                                 | `phase-2-query` (`1dc8fa8`)                                           | `bookings-read`, `admin-bookings-read`: 10/25/50 VU                            | Intel Xeon 2,2 GHz | `3759f88`          |
| E7                                 | `phase-2-idempotency` (`87960fe`)                                     | S2: 25/50/75/100 booking/s; S3: 50 VU                                              | Intel Xeon 2,2 GHz | `9986565`          |
| Final                              | `phase-2-final` (`93c2e67`)                                           | S3: 10/25/50 VU; S5: 500–2500 req/s; S6: 1500/2000 req/s và spike                | Intel Xeon 2,2 GHz | `93c2e67`          |

S5, S6 và hai kịch bản của E4 dùng dataset `large`: 600 suất, 45.372 booking, khoảng 201.000 dòng `booking_seats` (30% đã hủy).

**Cách đọc số liệu:**

- Mỗi mức đo 3 lượt. Bảng ghi **trung vị**, trong ngoặc là min–max.
- Chỉ kết luận "tốt hơn" hoặc "kém hơn" khi chênh lệch trung vị lớn hơn khoảng min–max của cả hai bên ([kế hoạch mục 13](ke-hoach-thuc-nghiem.md#13-tiêu-chí-kết-luận-chung)).
- **Chỉ so với baseline trong cùng phiên.** Mỗi phiên là một máy Kaggle khác nhau. Ví dụ, baseline chịu 1000 req/s trong phiên E2 nhưng chỉ 750 req/s trong phiên `final`.
- "Bền vững" nghĩa là p95 GET < 500 ms, p95 POST < 1000 ms, lỗi kỹ thuật < 1% và thiếu dưới 1% số request cần gửi.
- CPU là phần trăm của cả 4 vCPU.

## 3. E1: tranh ghế

A là `FOR UPDATE` trên suất chiếu, B là `FOR SHARE` cộng unique index, C là B cộng advisory lock từng ghế. Mỗi ô ghi hai phiên, theo thứ tự A→B→C / C→B→A.

### S2: đặt vé trên một suất hot

| Tải (booking/s) | A: POST p95 (ms) | B: POST p95 (ms) | C: POST p95 (ms) | Số lượt bền vững A | B          | C          |
| ---------------- | ---------------- | ---------------- | ---------------- | ----------------------- | ---------- | ---------- |
| 50               | 17 / 17          | 12 / 17          | 17 / 20          | 3/3 · 3/3              | 3/3 · 3/3 | 3/3 · 3/3 |
| 75               | 271 / 188        | 17 / 26          | 19 / 19          | 2/3 · 3/3              | 3/3 · 3/3 | 3/3 · 3/3 |
| 100              | 2479 / 2639      | 16 / 26          | 21 / 20          | 0/3 · 0/3              | 3/3 · 3/3 | 3/3 · 3/3 |
| 150              | 2797 / 3019      | 25 / 58          | 118 / 56         | 0/3 · 0/3              | 3/3 · 2/3 | 3/3 · 3/3 |
| 200              | 3147 / 2921      | 1225 / 1774      | 1756 / 1811      | 0/3 · 0/3              | 0/3 · 0/3 | 0/3 · 0/3 |

Khi gửi 200 booking/s, A chỉ hoàn thành 72 / 81 booking/s, B đạt 193 / 181 và C đạt 182 / 176.

![S2: số booking thành công mỗi giây, phiên A→B→C](performance/official-2026-12/e1-s2-bookings-per-s.png)

### S4 và S3

| Kịch bản                              | Chỉ số      | A           | B           | C           |
| --------------------------------------- | ------------- | ----------- | ----------- | ----------- |
| S4 đặt nhiều ghế chồng nhau, 50 VU | POST p95 (ms) | 207 / 245   | 70 / 71     | 52 / 59     |
| S3 tải hỗn hợp, 50 VU                | GET p95 (ms)  | 19,5 / 17,5 | 27,3 / 21,4 | 11,6 / 15,9 |
| S3 tải hỗn hợp, 50 VU                | POST p95 (ms) | 44,6 / 35,1 | 44,6 / 32,7 | 23,0 / 30,7 |

### Đối chiếu giả thuyết

| #                                              | Kết quả                                                                                                                                                                                     |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| H0 tính đúng                                | **Đạt theo bộ đếm k6:** mỗi lượt S1 có đúng một booking thắng, các request còn lại nhận 409. Chưa chạy `verify-contention.sql` trên database sau các lượt này |
| H1 A bị chặn bởi khóa suất                | **Đúng.** A dừng quanh 72–86 booking/s. Từ 75 booking/s, số request chờ khóa lên tới 9 trong pool 10 connection. Ngưỡng này thấp hơn ước lượng ban đầu (200–300)  |
| H2 B, C có throughput cao hơn                | **Đúng.** Mức bền vững khoảng gấp đôi A                                                                                                                                        |
| H3 chờ khóa làm chậm GET ở tải hỗn hợp | **Không kết luận được.** Ở 50 VU, C giảm GET p95 rõ rệt trong một phiên, còn B không giảm                                                                                |
| H4 không deadlock                             | **Đúng.** 0 deadlock trong mọi lượt S4                                                                                                                                             |

**Kết luận: chọn B.** B và C gần ngang nhau ở S2, và quy tắc đã định là ưu tiên phương án đơn giản hơn. Đánh đổi:

- C tốt hơn B ở S4 (p95 52–59 ms so với 70–71 ms).
- Ở S3 50 VU, GET p95 của B kém A rõ trong một phiên (17,5 → 21,4 ms). Bản ghép có cache không còn hiện tượng này ([mục 8](#8-bản-ghép-phase-2-final)).

## 4. E2: cache đọc

S5, seed `large`. Ba cặp cột đều theo thứ tự baseline → cache.

| Bậc (req/s) | Đạt được (req/s) | p95 (ms)    | CPU của DB   | Số lượt bền vững |
| ------------ | --------------------- | ----------- | ------------- | --------------------- |
| 500          | 500 → 500            | 6,8 → 4,0  | 12,7% → 2,7% | 3/3 → 3/3            |
| 750          | 750 → 750            | 11,2 → 4,2 | 17,9% → 3,7% | 3/3 → 3/3            |
| 1000         | 996 → 1000           | 77,7 → 5,5 | 23,4% → 4,6% | 2/3 → 3/3            |
| 1250         | 1128 → 1250          | 506 → 7,5  | 25,2% → 5,4% | 0/3 → 3/3            |
| 1500         | 1110 → 1496          | 841 → 17,8 | 25,1% → 6,3% | 0/3 → 2/3            |
| 2000         | 1138 → 1925          | 844 → 59,4 | 25,2% → 7,8% | 0/3 → 0/3            |
| 2500         | 1104 → 1993          | 881 → 91,0 | 25,2% → 8,1% | 0/3 → 0/3            |

![S5 của E2 theo từng bậc tải](performance/official-2026-12/e2-s5-stages.png)

- **Tải bền vững tối đa:** 1000 (750–1000) → 1500 (1250–1500) req/s.
- **Hit ratio:** khoảng 97% cho `theater-schedules` và `theater-showtimes`.
- **Ở tải thường cache giúp ít:** S3 ở 50 VU tăng từ 467 lên 474 req/s; GET p95 và POST p95 không khác biệt rõ.
- **Từ 2000 req/s,** cả máy đã dùng khoảng 94% CPU, riêng k6 khoảng 45%. Không coi đây là giới hạn của API.

**Kết luận: giữ.** Giả thuyết đúng: cache tăng tải đọc bền vững và giảm CPU của DB.

Cache cũng có mặt trái: dữ liệu có thể cũ khi chạy nhiều instance, tối đa bằng TTL 60 giây. Phần này thuộc E6, chưa đo.

## 5. E3: rate limiting

Giới hạn 32 request đồng thời, chờ tối đa 50 ms rồi trả 429. S6 trên seed `large`.

| Tải            | Bản     | Request thành công/s | p95 request được nhận (ms) | Bị từ chối (429) |
| --------------- | -------- | ---------------------- | ------------------------------ | ------------------- |
| 1500 req/s      | Baseline | 888 (851–906)         | 1180 (1175–1311)              | 0%                  |
|                 | E3       | 697 (696–713)         | 237 (224–237)                 | 43%                 |
| 2000 req/s      | Baseline | 891 (881–922)         | 1176 (1164–1207)              | 0%                  |
|                 | E3       | 674 (634–690)         | 342 (334–363)                 | 46%                 |
| Spike 500→2000 | Baseline | 769 (733–789)         | 928 (921–963)                 | 0%                  |
|                 | E3       | 690 (574–697)         | 138 (133–177)                 | 42%                 |

- **p95 giảm 71–80%** khi quá tải liên tục và 85% trong lúc spike.
- **Số request thành công giảm 21–24%** khi quá tải liên tục. Trong lúc spike, chênh lệch chưa đủ rõ để kết luận.
- **Hồi phục sau spike** mất 20 giây (10–90) ở baseline và 10 giây (10–20) ở E3, không khác biệt rõ.
- k6 không gửi đủ tải mục tiêu: baseline thiếu 41–55% số request, E3 thiếu 19–37%. Vì vậy hai bản không nhận đúng cùng một lượng request.

**Đối chiếu giả thuyết:** đúng về p95, **sai về số request thành công**. Baseline không sụt số request thành công khi quá tải, chỉ chậm đi nhiều và vẫn không có lỗi 5xx hay timeout.

**Kết luận: giữ, chấp nhận đánh đổi.** Limiter đổi một phần request lấy thời gian phản hồi ổn định. Khi ghép với cache, tỷ lệ bị từ chối giảm nhiều (mục 8).

## 6. E4: sửa N+1 của danh sách booking

| Danh sách                          | VU | p95 (ms): baseline → E4 | Throughput (req/s): baseline → E4 | Kết luận về p95     |
| ----------------------------------- | -- | ------------------------ | ---------------------------------- | ---------------------- |
| Của khách, `GET /bookings`      | 10 | 17,9 → 8,4              | 87 → 93                           | Tốt hơn              |
|                                     | 25 | 28,6 → 10,3             | 214 → 232                         | Tốt hơn              |
|                                     | 50 | 170 → 17,9              | 262 → 455                         | Tốt hơn              |
| Của Admin, `GET /admin/bookings` | 10 | 149 → 110               | 52 → 58                           | Không khác biệt rõ |
|                                     | 25 | 430 → 493               | 53 → 63                           | Không khác biệt rõ |
|                                     | 50 | 960 → 1432              | 55 → 64                           | **Kém hơn**    |

![GET p95 của danh sách booking của khách](performance/official-2026-12/e4-read-p95.png)

- **Danh sách của khách** cải thiện rõ ở mọi mức tải; throughput ở 50 VU tăng 74%.
- **Danh sách của Admin vẫn chậm.** Ở 50 VU, cả hai bản vượt ngưỡng p95 500 ms trong cả 3 lượt. Ở 25 VU, mỗi bản vượt ngưỡng 1 lượt.
- CPU của DB ở danh sách Admin là 72–86%, nên sửa N+1 không chạm tới nút thắt. Nhiều khả năng do thiếu index cho `ORDER BY created_at DESC, id DESC` trên `bookings`. Nguyên nhân này **chưa được xác nhận** bằng `EXPLAIN` trên dataset lớn.

**Kết luận: giữ.** Thay đổi nhỏ, không thêm migration. Giả thuyết "p95 tăng theo số booking của user" chưa được kiểm chứng trực tiếp: từ khi có phân trang, số query của N+1 phụ thuộc vào kích thước trang, và phép đo này không thay đổi số booking mỗi user.

## 7. E7: idempotency

| Kịch bản | Tải          | Booking/s: baseline → E7 | POST p95 (ms): baseline → E7 | Kết luận             |
| ---------- | ------------- | ------------------------- | ----------------------------- | ---------------------- |
| S2         | 25 booking/s  | 25 → 25                  | 12,8 → 14,1                  | Không khác biệt rõ |
| S2         | 50 booking/s  | 50 → 50                  | 11,9 → 14,8                  | Không khác biệt rõ |
| S2         | 75 booking/s  | 75 → 75                  | 14,2 → 18,7                  | Không khác biệt rõ |
| S2         | 100 booking/s | 96,2 → 90,7              | 1699 → 1916                  | **Kém hơn**    |
| S3         | 50 VU         | —                        | 25,9 → 29,7                  | Không khác biệt rõ |

- Ở 100 booking/s, khóa suất chiếu của A đã bão hòa, nên thao tác thêm của E7 làm giảm 5,8% số booking/s.
- **Nhiều instance:** chạy `load-test/local/verify-e7-multi-instance.ps1` trên bản ghép ở máy local, 10 request đồng thời cùng key qua 2 API cho một `201`, chín `200` có `Idempotency-Replayed: true` và đúng một booking.
- Chưa đo lượt retry dưới tải (gửi lại mỗi request một lần với cùng key).

**Kết luận: giữ.** Idempotency bảo vệ tính đúng khi client gửi lại request; overhead là đánh đổi đã chấp nhận trong ADR-006.

## 8. Bản ghép `phase-2-final`

Gồm E1-B, E2, E3, E4 và E7. Cả 42 lượt đều hoàn tất và đạt kiểm tra tính đúng. Rate limit **bật** ở S3 và S6, **tắt** ở S5 (`CINEMA_RATELIMIT_ENABLED=false`) vì script S5 tính 429 là status sai.

### S3: tải hỗn hợp

| VU | Throughput (req/s) | GET p95 (ms) | POST p95 (ms)                         | CPU của DB   |
| -- | ------------------ | ------------ | ------------------------------------- | ------------- |
| 10 | 93,6 → 95,6       | 10,0 → 4,4  | 17,9 → 14,0 (không khác biệt rõ) | 3,2% → 1,4%  |
| 25 | 235,8 → 239,9     | 9,1 → 3,8   | 15,3 → 12,1                          | 7,7% → 3,2%  |
| 50 | 464,1 → 478,3     | 12,4 → 4,2  | 21,9 → 14,3                          | 15,7% → 6,8% |

Throughput chỉ tăng 2–3% vì mỗi VU nghỉ 100 ms giữa các request. Cải thiện chính là độ trễ.

### S5: tải đọc tăng dần, rate limit tắt

| Bậc (req/s) | Đạt được (req/s) | p95 (ms)     | CPU của DB   | Số lượt bền vững |
| ------------ | --------------------- | ------------ | ------------- | --------------------- |
| 500          | 500 → 500            | 8,6 → 3,7   | 13,2% → 2,1% | 3/3 → 3/3            |
| 750          | 750 → 750            | 23,6 → 4,3  | 20,7% → 3,1% | 3/3 → 3/3            |
| 1000         | 910 → 998            | 538 → 9,7   | 25,6% → 3,9% | 0/3 → 3/3            |
| 1250         | 912 → 1249           | 988 → 12,9  | 25,6% → 4,5% | 0/3 → 3/3            |
| 1500         | 931 → 1493           | 1032 → 33,6 | 26,1% → 5,5% | 0/3 → 3/3            |
| 2000         | 888 → 1781           | 1045 → 77,6 | 24,8% → 6,7% | 0/3 → 0/3            |
| 2500         | 898 → 1791           | 1082 → 103  | 25,7% → 6,8% | 0/3 → 0/3            |

![S5 của bản ghép theo từng bậc tải](performance/official-2026-12/final-s5-stages.png)

Tải đọc bền vững tăng gấp đôi, **750 → 1500 req/s**, giống nhau ở cả 3 lượt. Từ 2000 req/s, cả máy dùng khoảng 94% CPU, riêng k6 khoảng 43%, nên chưa kết luận được trần của API. Vì rate limit tắt, 1500 req/s không phải công suất của cấu hình mặc định.

### S6: quá tải, rate limit bật

| Tải            | Bản     | Tải thực nhận (req/s) | Request thành công/s | p95 request được nhận (ms) | Bị từ chối (429) |
| --------------- | -------- | ------------------------ | ---------------------- | ------------------------------ | ------------------- |
| 1500 req/s      | Baseline | 826                      | 826 (733–829)         | 1246 (1198–1285)              | 0%                  |
|                 | Final    | 1421                     | 1319 (1251–1384)      | 135 (104–141)                 | 7%                  |
| 2000 req/s      | Baseline | 814                      | 814 (805–827)         | 1237 (1186–1301)              | 0%                  |
|                 | Final    | 1782                     | 1446 (1312–1449)      | 179 (176–194)                 | 19%                 |
| Spike 500→2000 | Baseline | 833                      | 833 (830–854)         | 845 (823–877)                 | 0%                  |
|                 | Final    | 1729                     | 1266 (1183–1288)      | 95 (93–96)                    | 27%                 |

![S6: số request thành công mỗi giây](performance/official-2026-12/final-s6-goodput.png)

- **Số request thành công tăng 60%, 78% và 52%** ở ba dạng tải, trong khi E3 đo riêng làm giảm 21–24%. Giải thích hợp lý nhất là cache rút ngắn thời gian giữ lượt xử lý của limiter, nhưng chưa có phép đo E2 + E3 riêng để xác nhận.
- **Hồi phục sau spike** không khác biệt rõ: 100 giây (10–120) → 90 giây (10–90). Baseline hồi phục ở 2/3 lượt, bản ghép 3/3.

## 9. Giới hạn và phần chưa đo

| Phần                                                     | Tình trạng                                                                                                     |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| E5 overhead                                               | Chưa so bật và tắt export metrics. Các lượt đo đều lấy mẫu `/actuator/prometheus` cho mọi bản    |
| E6 nhiều replica                                         | Chưa đo. `run-matrix.py` chỉ chạy một instance; nhóm chưa chốt giữ hay bỏ, ADR-005 vẫn là Proposed |
| S1, S2, S4 và danh sách booking trên `phase-2-final` | Chưa đo. Hiệu quả của E1 và E4 lấy từ phép đo từng tag riêng                                         |
| S3 ở 100 VU                                              | Chưa đo. Runner và seed giới hạn 50 VU                                                                      |
| `verify-contention.sql`                                 | Chưa chạy sau các lượt S1 chính thức                                                                      |
| Retry dưới tải của E7                                 | Chưa đo                                                                                                        |
| Index cho danh sách Admin                                | Chưa chạy `EXPLAIN` trên dataset lớn, chưa thêm index                                                    |
| Giới hạn 32 request của E3                             | Chọn từ lượt thử của bản chưa có cache, chưa chỉnh lại cho bản ghép                                |

API, PostgreSQL và k6 dùng chung 4 vCPU, nên số tuyệt đối chỉ đúng với môi trường này và không suy ra công suất production.

## 10. Bằng chứng

Trong [performance/official-2026-12/](performance/official-2026-12/), `<tên>` là `e1`, `e1-reverse`, `e2`, `e3`, `e4`, `e7` hoặc `final`:

| File                                                           | Nội dung                                                                       |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `<tên>-runs.csv`                                            | Số liệu từng lượt                                                          |
| `<tên>-comparison.csv`                                      | So với baseline cùng phiên, kèm kết luận tự động của `summarize.py` |
| `e2-stages.csv`, `final-stages.csv`                        | Từng bậc tải của S5                                                         |
| `e3-windows.csv`, `final-windows.csv`                      | Từng cửa sổ thời gian của S6                                               |
| [`evidence.json`](performance/official-2026-12/evidence.json) | Môi trường, commit của từng phiên và SHA-256 của file ZIP gốc          |

File ZIP chứa dữ liệu k6 thô nặng 129 MB – 1,2 GB mỗi phiên, vượt giới hạn file của GitHub, nên không commit. Bản gốc nằm ở Output của các notebook Kaggle `cinema-phase2-<tên>-official` (private).
