# BÁO CÁO PHA 2 — ĐÁNH GIÁ VÀ CẢI TIẾN HỆ THỐNG ĐẶT VÉ RẠP PHIM

## Mục lục

1. [Giới thiệu và mục tiêu Pha 2](#1-giới-thiệu-và-mục-tiêu-pha-2)
2. [Tổng quan các phương án cải tiến](#2-tổng-quan-các-phương-án-cải-tiến)
3. [Thiết kế thực nghiệm và cách đọc kết quả](#3-thiết-kế-thực-nghiệm-và-cách-đọc-kết-quả)
4. [Đánh giá từng cải tiến](#4-đánh-giá-từng-cải-tiến)
5. [Đánh giá bản ghép cuối](#5-đánh-giá-bản-ghép-cuối)
6. [Phụ lục và bằng chứng](#6-phụ-lục-và-bằng-chứng)

## 1. Giới thiệu và mục tiêu Pha 2

### 1.1. Bối cảnh

Hệ thống Cinema API phục vụ việc xem phim, tra cứu lịch chiếu, xem trạng thái ghế và đặt vé. Khách hàng có thể đăng nhập, tạo booking, xem và hủy booking của mình; quản trị viên quản lý dữ liệu phim, phòng và suất chiếu. Hệ thống sử dụng Spring Boot, PostgreSQL và kiến trúc modular monolith.

Pha 1 tập trung xây dựng các chức năng nghiệp vụ và kiểm tra khả năng hoạt động của hệ thống, bao gồm quản lý phim, suất chiếu, ghế và đặt vé. Kết quả kiểm thử tải ban đầu cung cấp cơ sở để đánh giá hệ thống trước khi thực hiện các cải tiến về hiệu năng và khả năng vận hành.

Pha 2 tập trung nâng cao hiệu năng xử lý, tính đúng khi nhiều khách đặt vé đồng thời, khả năng đáp ứng khi quá tải và khả năng giám sát hệ thống. Nhóm phân tích các hạn chế của phiên bản ban đầu, thiết kế và triển khai các giải pháp như điều chỉnh cơ chế khóa, tối ưu truy vấn, lưu đệm dữ liệu đọc, giới hạn tải và xử lý yêu cầu đặt vé gửi lại. Đồng thời, nhóm bổ sung công cụ giám sát và xây dựng hạ tầng chạy nhiều tiến trình của cùng ứng dụng để phục vụ việc đánh giá khả năng mở rộng.

Hiệu quả của từng giải pháp được đánh giá bằng cách so sánh hệ thống trước và sau cải tiến trong cùng điều kiện thử nghiệm. Sau đó, các giải pháp được lựa chọn được tích hợp thành một phiên bản chung và đo lại để đánh giá hiệu quả tổng thể.

### 1.2. Câu hỏi nghiên cứu

| Vấn đề cần kiểm chứng                                        | Cải tiến                     | Mục tiêu đánh giá                                                                       |
| ------------------------------------------------------------------ | ------------------------------ | -------------------------------------------------------------------------------------------- |
| Các booking khác ghế nhưng cùng suất phải chờ nhau         | E1 — Kiểm soát đồng thời | Tăng số booking xử lý mỗi giây, giữ tính đúng đắn                                |
| Các request đọc lặp lại cùng dữ liệu                       | E2 — Cache đọc              | Giảm CPU của DB, tăng tải đọc bền vững                                               |
| Request chờ lâu khi tải vượt khả năng xử lý               | E3 — Giới hạn đồng thời  | Giữ độ trễ của request được nhận trong mức kiểm soát                             |
| Danh sách booking phát sinh nhiều truy vấn lấy ghế           | E4 — Sửa N+1                 | Giảm p95 và chi phí truy cập DB trên dataset lớn                                       |
| Client gửi lại cùng một ý định đặt vé                    | E7 — Idempotency              | Trả lại booking đã tạo, hỗ trợ retry an toàn                                         |
| Khó xác định hệ thống chậm ở đâu                         | E5 — Observability            | Quan sát HTTP, pool kết nối, JVM và nghiệp vụ; đánh giá chi phí giám sát         |
| Công suất và khả năng phục vụ phụ thuộc một API instance | E6 — Nhiều instance          | Đánh giá khả năng mở rộng qua nginx và tính đúng đắn khi chạy nhiều instance |

Mỗi cải tiến được đánh giá dựa trên **hiệu quả, tính đúng và chi phí đánh đổi** để quyết định áp dụng. Với E7 đặt tính đúng khi client gửi lại yêu cầu đặt vé làm mục tiêu ưu tiên.

## 2. Tổng quan các phương án cải tiến

| Cải tiến                                 | Baseline — Trước cải tiến          | Pha 2 — Giải pháp                                                                          |
| ------------------------------------------ | --------------------------------------- | --------------------------------------------------------------------------------------------- |
| **E1 — Kiểm soát đồng thời**   | Khóa độc quyền suất chiếu         | Triển khai khóa chia sẻ suất chiếu (B) và khóa chia sẻ kết hợp khóa từng ghế (C) |
| **E2 — Cache dữ liệu đọc**      | Đọc trực tiếp từ DB                | Cache bằng Caffeine, xóa cache khi ghi                                                      |
| **E3 — Giới hạn đồng thời**    | Chưa giới hạn request đồng thời   | Giới hạn request đồng thời, trả 429 khi hết thời gian chờ                            |
| **E4 — Tối ưu truy vấn booking** | Truy vấn ghế riêng cho từng booking | Lấy ghế theo lô cho mỗi trang booking                                                     |
| **E7 — Idempotency**                | Chưa nhận diện request gửi lại     | Dùng idempotency key để trả lại booking đã tạo                                        |
| **E5 — Giám sát hệ thống**      | Log và kết quả kiểm thử tải       | Thu thập metrics bằng Prometheus, hiển thị bằng Grafana                                  |
| **E6 — Nhiều API instance**        | Một API instance                       | Xây dựng hạ tầng nhiều API sau nginx                                                     |

## 3. Thiết kế thực nghiệm và cách đọc kết quả

### 3.1. Môi trường và quy trình

| Thành phần        | Cấu hình của các phiên đo chính thức            |
| ------------------- | ------------------------------------------------------- |
| Máy chạy          | Kaggle CPU, 4 vCPU, khoảng 32 GB RAM                   |
| Ứng dụng          | Spring Boot, OpenJDK 21.0.13, JVM `-Xms256m -Xmx768m` |
| Database            | PostgreSQL 16.15; phiên bản ghép cuối dùng 16.16   |
| Pool kết nối      | Hikari, mặc định 10 connection                       |
| Công cụ tạo tải | k6 2.4.0                                                |
| Cách triển khai   | API, PostgreSQL và k6 chạy cùng máy                 |
| Số lượt đo      | 3 lượt/mỗi phương án tại mỗi mức tải          |

### 3.2. Dữ liệu thử nghiệm

| Bộ dữ liệu | Nội dung và quy mô                                                                                         | Mục đích                                                          |
| ------------- | ------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `all`       | 950 phim đang hiển thị; ở mức 50 VU có 1 phòng, 2 suất, 109 ghế và 150 tài khoản                  | Đo tải hỗn hợp và các trường hợp tranh ghế                 |
| `hot`       | Gồm dữ liệu cơ bản và thêm một suất chiếu với 400 ghế, 400 tài khoản riêng                     | Đo nhiều booking trên cùng suất mà không tranh cùng ghế     |
| `large`     | Gồm dữ liệu cơ bản và thêm 600 suất, 45.372 booking, khoảng 201.000 dòng ghế đặt (30% đã hủy) | Đo tải đọc, quá tải và truy vấn booking trên dữ liệu lớn |

### 3.3. Giới thiệu các kịch bản

| Kịch bản                                                            | Dữ liệu | Tình huống mô phỏng                                                                                                             | Cấu hình chính thức                                                                                                                                 | Chỉ số hoặc kết quả cần theo dõi                                                         |
| --------------------------------------------------------------------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| **S1 — Tranh một ghế** <br />(`contention.js`)             | `all`   | Nhiều user đồng thời đặt cùng một ghế, mỗi user gửi một request                                                         | 10/25/50 VU; không warm-up, mỗi VU đặt một lần                                                                                                    | Một phản hồi 201; các phản hồi còn lại là 409 `SEAT_ALREADY_BOOKED`                  |
| **S2 — Suất hot** <br />(`hot-showtime.js`)                 | `hot`   | Gửi booking ở tốc độ cố định trên cùng suất; mỗi VU đặt ghế riêng rồi hủy                                         | E1: 25/50/75/100/150/200 booking/s; E7: 25/50/75/100 booking/s <br />Warm-up 30 giây, đo 120 giây/mức                                               | Booking/s hoàn thành, POST p95, tải thiếu, số request chờ khóa                           |
| **S3 — Tải hỗn hợp** <br />(`booking.js`)                 | `all`   | 35% đọc danh sách phim, 25% lịch chiếu, 25% trạng thái ghế, 10% đặt vé, 5% xem booking; cleanup phát sinh thêm request | 10/25/50 VU; E2 và E7 dùng 50 VU <br />Nghỉ 100 ms/thao tác; warm-up 30 giây, đo 120 giây/mức                                                   | Throughput, GET/POST p95, tỷ lệ lỗi                                                          |
| **S4 — Nhiều ghế chồng nhau** <br />(`overlap.js`)        | `all`   | Các user đặt tập 2–4 ghế giao nhau, thay đổi thứ tự ghế để kiểm tra tranh chấp và deadlock                          | 25/50 VU; không warm-up, đo 60 giây/mức                                                                                                             | POST p95, kết quả tranh ghế, số deadlock                                                    |
| **S5 — Tải đọc tăng dần** <br />(`stress-read.js`)      | `large` | Tăng tốc độ đọc danh sách phim, lịch chiếu và trạng thái ghế theo bậc để tìm điểm bão hòa                      | 500/750/1.000/1.250/1.500/2.000/2.500 req/s <br />Warm-up 30 giây; giữ 60 giây/bậc, chuyển bậc 10 giây; loại thời gian chuyển khỏi số liệu | Tốc độ đạt được, GET p95, tải thiếu, tải bền vững tối đa, CPU API/DB/k6          |
| **S6 — Quá tải** <br />(`overload.js`)                     | `large` | Tạo tải đọc cao liên tục hoặc tăng đột ngột rồi hạ tải để đánh giá từ chối và hồi phục                      | Warm-up 30 giây <br />Steady: 1.500/2.000 req/s, đo 120 giây/mức <br />Spike: 500 → 2.000 → 500 req/s trong 60 → 60 → 120 giây                 | Goodput (2xx/s), p95 request được nhận, tỷ lệ 429, lỗi kỹ thuật, thời gian hồi phục |
| **Đọc booking của khách** <br />(`bookings-read.js`)      | `large` | User có nhiều booking đọc các trang danh sách của mình                                                                      | 10/25/50 VU; nghỉ 100 ms/thao tác <br />Warm-up 30 giây, đo 120 giây/mức                                                                          | GET p95, throughput, ảnh hưởng của batch fetch                                              |
| **Đọc booking của Admin** <br />(cùng script, target Admin) | `large` | Admin đọc danh sách booking toàn hệ thống có phân trang                                                                     | 10/25/50 VU; nghỉ 100 ms/thao tác <br />Warm-up 30 giây, đo 120 giây/mức                                                                          | GET p95, throughput, CPU DB                                                                     |

### 3.4. Lưu ý về số lượt bền vững

- **Số lượt bền vững** là số lượt đạt yêu cầu trên tổng ba lượt tại mỗi mức tải;
- Một lượt bền vững phải đáp ứng các ngưỡng áp dụng cho kịch bản: p95 GET < 500 ms, p95 POST booking < 1.000 ms, lỗi kỹ thuật < 1%, tải thiếu < 1% và các kiểm tra tính đúng tương ứng.
- p95 trung vị thấp hơn ngưỡng chưa bảo đảm cả ba lượt đều bền vững.

## 4. Đánh giá từng cải tiến

### 4.1. E1 — Giảm tranh khóa khi nhiều khách đặt cùng suất

#### Cách triển khai

| Phương án                      | Cơ chế                                                                         | Đánh đổi chính                                                                                |
| --------------------------------- | -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| **A — Baseline**           | `FOR UPDATE` trên suất, kiểm tra ghế, lưu booking                         | Dễ kiểm soát nhưng booking cùng suất phải chờ nhau                                         |
| **B — Khóa chia sẻ**     | `FOR SHARE` trên suất; partial unique index bảo vệ ghế đang được giữ | Cho phép khác ghế chạy đồng thời; phải ánh xạ lỗi unique thành 409 và rollback đúng |
| **C — B cộng khóa ghế** | Bổ sung advisory lock theo suất/ghế, lấy khóa theo thứ tự                 | **Thêm thao tác khóa từng ghế, tăng độ phức tạp và phụ thuộc PostgreSQL**       |

#### Kết quả kiểm chứng

Hai phiên đo thực hiện theo thứ tự **phiên 1: A→B→C** và **phiên 2: C→B→A**. Kí hiệu: (phiên 1/phiên 2);  p95 là trung vị của ba lượt đo trong mỗi phiên.

##### S2 — Đặt vé trên một suất hot

| Tải mục tiêu (booking/s) | A: POST p95 (ms) | B: POST p95 (ms) | C: POST p95 (ms) | Lượt bền vững A | Lượt bền vững B | Lượt bền vững C |
| --------------------------- | ---------------- | ---------------- | ---------------- | ------------------- | ------------------- | ------------------- |
| 50                          | 17 / 17          | 12 / 17          | 17 / 20          | 3/3 · 3/3          | 3/3 · 3/3          | 3/3 · 3/3          |
| 75                          | 271 / 188        | 17 / 26          | 19 / 19          | 2/3 · 3/3          | 3/3 · 3/3          | 3/3 · 3/3          |
| 100                         | 2.479 / 2.639    | 16 / 26          | 21 / 20          | 0/3 · 0/3          | 3/3 · 3/3          | 3/3 · 3/3          |
| 150                         | 2.797 / 3.019    | 25 / 58          | 118 / 56         | 0/3 · 0/3          | 3/3 · 2/3          | 3/3 · 3/3          |
| 200                         | 3.147 / 2.921    | 1.225 / 1.774    | 1.756 / 1.811    | 0/3 · 0/3          | 0/3 · 0/3          | 0/3 · 0/3          |

![S2: số booking thành công mỗi giây của A, B, C trong phiên đầu](performance/official-2026-12/e1-s2-bookings-per-s.png)

**Nhận xét:** B/C giảm tranh khóa và chịu tải tốt hơn A; ở mức tải cao nhất, cả ba phương án đều không còn bền vững.

##### S3 — Tải hỗn hợp

| Chỉ số tại 50 VU | A           | B           | C           |
| ------------------- | ----------- | ----------- | ----------- |
| GET p95 (ms)        | 19,5 / 17,5 | 27,3 / 21,4 | 11,6 / 15,9 |
| POST p95 (ms)       | 44,6 / 35,1 | 44,6 / 32,7 | 23,0 / 30,7 |

**Nhận xét:** C có xu hướng giảm độ trễ; B chưa cải thiện đồng đều tải hỗn hợp.

##### S4 — Đặt nhiều ghế chồng nhau

| Chỉ số tại 50 VU | A         | B       | C       |
| ------------------- | --------- | ------- | ------- |
| POST p95 (ms)       | 207 / 245 | 70 / 71 | 52 / 59 |

**Nhận xét:** B/C giảm độ trễ khi đặt nhiều ghế chồng nhau; không ghi nhận deadlock.

#### Quyết định

**Kết luận: chọn B.** B và C gần ngang nhau ở S2, ưu tiên phương án đơn giản hơn. Đánh đổi:

- C tốt hơn B ở S4 (p95 52–59 ms so với 70–71 ms).
- Ở S3 50 VU, GET p95 của B kém A rõ trong một phiên (17,5 → 21,4 ms). Bản ghép có cache không còn hiện tượng này ([mục 5](#5-đánh-giá-bản-ghép-cuối)).

### 4.2. E2 — Cache dữ liệu đọc

#### Cách triển khai

E2 sử dụng Caffeine qua Spring Cache, giới hạn 5.000 mục cho mỗi cache, thời hạn lưu (TTL) 60 giây và xóa cache khi thao tác ghi tương ứng xảy ra.

Cache chứa dữ liệu phim, lịch và snapshot suất kèm sơ đồ ghế. Trạng thái ghế đã đặt và booking tiếp tục đọc theo luồng dữ liệu hiện hành để giữ tính đúng. Cấu hình cache này được đánh giá trên một instance.

#### Kết quả kiểm chứng

##### S5 — Tải đọc tăng dần

**Bộ dữ liệu:** `large`. Các cặp số thể hiện baseline → cache, trung vị ba lượt đo cùng phiên.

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

#### Quyết định

**Kết luận: giữ.** Giả thuyết đúng: cache tăng tải đọc bền vững và giảm CPU của DB.

Cache cũng có mặt trái: dữ liệu có thể cũ khi chạy nhiều instance, tối đa bằng TTL 60 giây. Phần này thuộc E6.

### 4.3. E3 — Giữ độ trễ ổn định khi quá tải

#### Cách triển khai

E3 đặt semaphore tại filter để giới hạn 32 request xử lý đồng thời trên mỗi instance. Request chờ tối đa 50 ms, sau đó nhận 429 nếu chưa có lượt xử lý. Phản hồi có `Retry-After` để client biết cần thử lại.

Mục tiêu là đánh giá đồng thời **độ trễ của request được nhận** và **số request thành công**.

#### Kết quả kiểm chứng

##### S6 — Quá tải liên tục và tăng tải đột ngột

**Bộ dữ liệu:** `large`. So sánh baseline với E3 trong cùng phiên; p95 chỉ tính trên request được nhận (2xx).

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

#### Quyết định

**Kết luận: giữ, chấp nhận đánh đổi.** Limiter đổi một phần request lấy thời gian phản hồi ổn định. Khi ghép với cache, tỷ lệ bị từ chối giảm nhiều ([mục 5](#5-đánh-giá-bản-ghép-cuối)).

### 4.4. E4 — Sửa N+1 khi đọc danh sách booking

#### Cách triển khai

E4 sử dụng batch fetch: lấy ghế theo lô cho tập booking trong trang rồi ghép kết quả vào từng booking. Cách này loại bỏ N truy vấn lấy ghế riêng lẻ khi trang có N booking.

#### Kết quả kiểm chứng

##### Đọc danh sách booking của khách và Admin

**Kịch bản:** `bookings-read` và `admin-bookings-read`, tải 10/25/50 VU. **Bộ dữ liệu:** `large`. Các cặp số thể hiện baseline → E4, trung vị ba lượt đo cùng phiên.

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

#### Quyết định

**Kết luận: giữ.** Thay đổi nhỏ, không thêm migration. Giả thuyết "p95 tăng theo số booking của user" chưa được kiểm chứng trực tiếp: từ khi có phân trang, số query của N+1 phụ thuộc vào kích thước trang, và phép đo này không thay đổi số booking mỗi user.

### 4.5. E7 — Retry an toàn bằng idempotency key

#### Cách triển khai

E7 nhận diện cùng một ý định đặt vé bằng cặp user/key và hash payload. Bản ghi idempotency được lưu cùng transaction tạo booking để kết quả đặt vé và trạng thái xử lý key cùng được commit hoặc rollback.

Key mới tạo booking trả 201; cùng key và payload trả booking đã có bằng 200 với `Idempotency-Replayed: true`. Dùng lại key với payload khác bị từ chối.

#### Kết quả kiểm chứng

**Kịch bản và bộ dữ liệu:** S2 dùng `hot`, S3 dùng `all`. Các cặp số thể hiện baseline → E7, trung vị ba lượt đo cùng phiên.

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

#### Quyết định

**Kết luận: giữ.** Idempotency bảo vệ tính đúng khi client gửi lại request; overhead là đánh đổi đã chấp nhận trong ADR-006.

### 4.6. E5 — Quan sát để giải thích kết quả

#### Cách triển khai

Pha 1 chưa yêu cầu Prometheus/Grafana trong sản phẩm. Trong các phép đo Pha 2, cả baseline và phương án cải tiến đều được lấy mẫu `/actuator/prometheus`. Vì vậy, E5 cần so sánh bật/tắt export trên cùng phiên bản để xác định chi phí giám sát.

Kết quả k6 cho biết client gặp latency hoặc lỗi ở mức nào. E5 bổ sung góc nhìn bên trong để giải thích hiện tượng: HTTP theo route/status, Hikari active/idle/pending, CPU, JVM và counter booking. Runner lấy mẫu `/actuator/prometheus`; stack local có Prometheus lưu chuỗi thời gian và Grafana hiển thị dashboard.

| Quan sát                                                     | Câu hỏi có thể giải đáp                                    | Bằng chứng hoặc trạng thái                                                       |
| ------------------------------------------------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| p95/RPS theo route và instance                               | Request nào chậm, tải phân bố ở đâu?                      | Dashboard local đã được kiểm tra                                                |
| Hikari active/pending và dữ liệu chờ khóa từ PostgreSQL | Request chờ kết nối hay đang giữ connection để chờ khóa? | E1 ghi nhận tới 9 request chờ khóa; dữ liệu lock do runner truy vấn PostgreSQL |
| CPU API/DB/k6                                                 | Thành phần nào dùng tài nguyên khi tăng tải?              | E2/final cho thấy k6 cũng chiếm phần lớn CPU ở bậc cao                         |
| Hit ratio cache                                               | Cache có giảm truy cập DB trong workload này?                 | E2 khoảng 97% ở cache lịch và snapshot suất                                      |
| Counter tạo booking/xung đột                               | Kết quả nghiệp vụ có phù hợp workload?                     | Demo local kiểm tra counter và S1 qua nginx                                         |

#### Kết quả kiểm chứng

##### S3 và S5 — Chi phí giám sát

**Kịch bản dự kiến:** S3 tại 50 VU với dữ liệu `all`; S5 với dữ liệu `large`. Preset `e5` chạy cùng phiên bản, so sánh bật/tắt export metrics và tắt limiter ở S5.

Chưa so bật và tắt export metrics. Các lượt đo đều lấy mẫu `/actuator/prometheus` cho mọi bản

##### Kiểm tra giám sát local

Demo local xác nhận hai scrape target và dashboard hoạt động, histogram HTTP có dữ liệu, metrics JVM/Hikari/booking được thu thập. Hướng dẫn và phạm vi kiểm tra được lưu tại [tài liệu demo](demo-scale-observability.md). Demo này chưa chứng minh bão hòa connection pool; p95 Grafana và k6 có phạm vi, cửa sổ đo khác nhau.

#### Quyết định

`ket-qua.md` chưa có kết luận định lượng hoặc quyết định riêng về overhead E5; cần bổ sung kết quả phép đo bật/tắt export metrics.

### 4.7. E6 — Mở rộng nhiều API instance qua nginx

#### Mục tiêu và triển khai

API sử dụng JWT và không phụ thuộc session trong một tiến trình, nên có thể đặt nhiều instance sau nginx. Hạ tầng local gồm hai API cùng database và JWT secret, nginx round-robin, khởi động API lần lượt để hoàn thành migration. Header `X-Cinema-Upstream` phục vụ xác nhận request tới các upstream khác nhau.

```mermaid
flowchart LR
    K["k6 hoặc client"] --> N[nginx]
    N --> A1[API 1]
    N --> A2[API 2]
    A1 --> D[(PostgreSQL dùng chung)]
    A2 --> D
    P[Prometheus] -->|Scrape metrics| A1
    P -->|Scrape metrics| A2
    G[Grafana] -->|Truy vấn metrics| P
```

Sơ đồ mô tả stack demo local, kết hợp hạ tầng nhiều instance của E6 với giám sát của E5. Prometheus lấy metrics trực tiếp từ từng API mỗi 5 giây, Grafana hiển thị dashboard. Stack còn có Redis phục vụ hạ tầng thử nghiệm; kết quả cache E2 đã đo sử dụng Caffeine. Phép đo nhiều instance và so Caffeine/Redis của E6 chưa có kết quả chính thức.

Hạ tầng và kiểm tra chức năng đã có. Phép đo hiệu năng nhiều instance chưa nằm trong kết quả chính thức; [ADR-005](adr/005-mo-rong-ngang.md) vẫn ở trạng thái Proposed.

#### Thiết kế đánh giá cần bổ sung

| Cặp so sánh                                         | Kịch bản                                                | Kết quả cần thu thập                                                                |
| ----------------------------------------------------- | --------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Một API trực tiếp / một API qua nginx             | Cùng workload và mức tải                              | Chi phí proxy: p95, throughput, CPU nginx                                              |
| Một API qua nginx / hai API qua nginx                | S5 tăng tải, cùng code, dữ liệu và cấu hình cache | Tải bền vững tối đa, p95 cùng mức tải, tải thiếu, CPU và tải từng instance |
| Hai instance với Caffeine / phương án Redis chung | Ghi rồi liên tục đọc qua nginx; S5                   | Cửa sổ dữ liệu cũ và chi phí đọc cache                                         |
| Kiểm tra tính đúng khi chạy nhiều instance      | S1 và kiểm tra replay E7 qua nginx                      | Một booking thắng khi tranh ghế; cùng key trả cùng booking                        |

Theo kế hoạch, cấu hình một API dùng core 0; cấu hình hai API thêm API 2 ở core 1; DB ở core 2; nginx/k6 ở core 3. Kết quả sau này sẽ đánh giá khả năng mở rộng **khi cấp thêm tài nguyên API**. Cache và trạng thái limiter phải được ghi rõ để giải thích khác biệt khi mỗi instance có cache/semaphore riêng.

#### Đánh giá hiện tại

Nginx và hai API đã chạy được trong demo, E7 đã có kiểm tra replay qua hai instance. Chưa có bằng chứng định lượng rằng E6 làm p95 giảm hay throughput tăng bao nhiêu; cũng chưa có kết luận về phục vụ khi một instance ngừng hoạt động. Các chỉ số tăng tốc của bản ghép ở mục 5 thuộc phép đo một instance.

## 5. Đánh giá bản ghép cuối

### 5.1. Thành phần và mục tiêu

Phiên bản hoàn thiện tích hợp các cải tiến **E1 (phương án B), E2, E3, E4 và E7** để đánh giá hiệu quả khi các giải pháp cùng hoạt động.

| Workload | Trạng thái limiter ở final                 | Mục đích                                                              |
| -------- | --------------------------------------------- | ------------------------------------------------------------------------ |
| S3       | Bật                                          | Đánh giá cấu hình có limiter ở tải thường                      |
| S5       | Tắt bằng `CINEMA_RATELIMIT_ENABLED=false` | Đo sức chịu tải đọc; script S5 xem 429 là status ngoài dự kiến |
| S6       | Bật                                          | Đánh giá request thành công và từ chối khi quá tải             |

### 5.2. S3 — Tải hỗn hợp ở mức thường

Các cặp số trong bảng biểu diễn baseline → final của cùng phiên.

| VU | Throughput (req/s) | GET p95 (ms) | POST p95 (ms) | CPU DB        |
| -- | ------------------ | ------------ | ------------- | ------------- |
| 10 | 93,6 → 95,6       | 10,0 → 4,4  | 17,9 → 14,0 (không khác biệt rõ)  | 3,2% → 1,4%  |
| 25 | 235,8 → 239,9     | 9,1 → 3,8   | 15,3 → 12,1  | 7,7% → 3,2%  |
| 50 | 464,1 → 478,3     | 12,4 → 4,2  | 21,9 → 14,3  | 15,7% → 6,8% |

![GET p95 của workload hỗn hợp trong phiên final](performance/official-2026-12/final-s3-get-p95.png)

**Nhận xét:** Throughput chỉ tăng 2–3% vì mỗi VU nghỉ 100 ms giữa các request. Cải thiện chính là độ trễ.

### 5.3. S5 — Khả năng chịu tải đọc, limiter tắt

| Tải mục tiêu (req/s) | Tốc độ đạt được (req/s) | p95 (ms)      | CPU DB        | Lượt bền vững |
| ----------------------- | ------------------------------- | ------------- | ------------- | ----------------- |
| 500                     | 500 → 500                      | 8,6 → 3,7    | 13,2% → 2,1% | 3/3 → 3/3        |
| 750                     | 750 → 750                      | 23,6 → 4,3   | 20,7% → 3,1% | 3/3 → 3/3        |
| 1.000                   | 910 → 998                      | 538 → 9,7    | 25,6% → 3,9% | 0/3 → 3/3        |
| 1.250                   | 912 → 1.249                    | 988 → 12,9   | 25,6% → 4,5% | 0/3 → 3/3        |
| 1.500                   | 931 → 1.493                    | 1.032 → 33,6 | 26,1% → 5,5% | 0/3 → 3/3        |
| 2.000                   | 888 → 1.781                    | 1.045 → 77,6 | 24,8% → 6,7% | 0/3 → 0/3        |
| 2.500                   | 898 → 1.791                    | 1.082 → 103  | 25,7% → 6,8% | 0/3 → 0/3        |

![Tải đọc tăng dần: baseline và final trong cùng phiên](performance/official-2026-12/final-s5-stages.png)

**Nhận xét:** Tải đọc bền vững tăng gấp đôi, **750 → 1500 req/s**, giống nhau ở cả 3 lượt. Từ 2000 req/s, cả máy dùng khoảng 94% CPU, riêng k6 khoảng 43%, nên chưa kết luận được trần của API. Vì rate limit tắt, 1500 req/s không phải công suất của cấu hình mặc định.

### 5.4. S6 — Hiệu quả khi quá tải, limiter bật

| Dạng tải            | Bản     | Tốc độ thực gửi (req/s) | Goodput (2xx/s) | p95 request được nhận (ms) | 429 |
| --------------------- | -------- | ---------------------------- | --------------- | ------------------------------ | --- |
| Steady 1.500 req/s    | Baseline | 826                          | 826             | 1.246                          | 0%  |
| Steady 1.500 req/s    | Final    | 1.421                        | 1.319           | 135                            | 7%  |
| Steady 2.000 req/s    | Baseline | 814                          | 814             | 1.237                          | 0%  |
| Steady 2.000 req/s    | Final    | 1.782                        | 1.446           | 179                            | 19% |
| Pha spike 2.000 req/s | Baseline | 833                          | 833             | 845                            | 0%  |
| Pha spike 2.000 req/s | Final    | 1.729                        | 1.266           | 95                             | 27% |

![Số request thành công mỗi giây trong S6 của bản ghép](performance/official-2026-12/final-s6-goodput.png)

**Nhận xét:**

- **Số request thành công tăng 60%, 78% và 52%** ở ba dạng tải, trong khi E3 đo riêng làm giảm 21–24%. Giải thích hợp lý nhất là cache rút ngắn thời gian giữ lượt xử lý của limiter, nhưng chưa có phép đo E2 + E3 riêng để xác nhận.
- **Hồi phục sau spike** không khác biệt rõ: 100 giây (10–120) → 90 giây (10–90). Baseline hồi phục ở 2/3 lượt, bản ghép 3/3.

### 5.5. Tổng hợp ý nghĩa của bản ghép

| Góc đánh giá                   | Baseline  | Final       | Ý nghĩa                                                          |
| ---------------------------------- | --------- | ----------- | ------------------------------------------------------------------ |
| S3, GET p95 tại 50 VU             | 12,4 ms   | 4,2 ms      | Giảm độ trễ tải đọc thường                                |
| S3, POST p95 tại 50 VU            | 21,9 ms   | 14,3 ms     | Luồng tạo booking vẫn đáp ứng tốt khi ghép các thay đổi |
| S5, tải đọc bền vững tối đa | 750 req/s | 1.500 req/s | Gấp đôi trong phiên đo, limiter tắt                          |
| S6 steady 1.500, goodput           | 826 2xx/s | 1.319 2xx/s | Tăng khoảng 60%, limiter bật                                    |
| S6 steady 2.000, p95 2xx           | 1.237 ms  | 179 ms      | Giảm khoảng 86%, đổi lại 19% phản hồi 429                   |

Kết quả bản ghép xác nhận lợi ích của cấu hình được chọn trên một instance trong môi trường đo. Hiệu quả S1/S2/S4 và đọc booking của chính bản ghép chưa được đo; các kết luận chi tiết về E1/E4 ở mục 4 sử dụng phiên bản thí nghiệm riêng.

## 6. Phụ lục và bằng chứng

### 6.1. Phiên bản ứng dụng và công cụ đo

| Thí nghiệm     | Phiên bản so với baseline `ad9548a`                                  | Commit công cụ đo |
| ---------------- | ------------------------------------------------------------------------- | -------------------- |
| E1, hai thứ tự | `phase-2-share-lock` (`b560444`), `phase-2-seat-lock` (`dde8bd5`) | `c086baa`          |
| E2               | `phase-2-cache` (`3659720`)                                           | `446c711`          |
| E3               | `phase-2-ratelimit` (`964581f`)                                       | `c086baa`          |
| E4               | `phase-2-query` (`1dc8fa8`)                                           | `3759f88`          |
| E7               | `phase-2-idempotency` (`87960fe`)                                     | `9986565`          |
| Final            | `phase-2-final`, phiên bản ứng dụng tại `93c2e67`                | `93c2e67`          |

Tên phiên bản và commit trong bảng theo hồ sơ phiên đo. Khi tái lập cần kiểm tra ref tồn tại và đối chiếu commit ứng dụng cùng commit công cụ; báo cáo không dùng HEAD hiện tại làm đại diện cho mọi phiên đã đo.

### 6.2. Số liệu từng lượt và so sánh

| Bộ đo     | Số liệu từng lượt                                                 | So sánh với baseline                                                             |
| ----------- | ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| E1, A→B→C | [e1-runs.csv](performance/official-2026-12/e1-runs.csv)                 | [e1-comparison.csv](performance/official-2026-12/e1-comparison.csv)                 |
| E1, C→B→A | [e1-reverse-runs.csv](performance/official-2026-12/e1-reverse-runs.csv) | [e1-reverse-comparison.csv](performance/official-2026-12/e1-reverse-comparison.csv) |
| E2          | [e2-runs.csv](performance/official-2026-12/e2-runs.csv)                 | [e2-comparison.csv](performance/official-2026-12/e2-comparison.csv)                 |
| E3          | [e3-runs.csv](performance/official-2026-12/e3-runs.csv)                 | [e3-comparison.csv](performance/official-2026-12/e3-comparison.csv)                 |
| E4          | [e4-runs.csv](performance/official-2026-12/e4-runs.csv)                 | [e4-comparison.csv](performance/official-2026-12/e4-comparison.csv)                 |
| E7          | [e7-runs.csv](performance/official-2026-12/e7-runs.csv)                 | [e7-comparison.csv](performance/official-2026-12/e7-comparison.csv)                 |
| Final       | [final-runs.csv](performance/official-2026-12/final-runs.csv)           | [final-comparison.csv](performance/official-2026-12/final-comparison.csv)           |

Số liệu theo bậc S5 nằm trong [e2-stages.csv](performance/official-2026-12/e2-stages.csv) và [final-stages.csv](performance/official-2026-12/final-stages.csv). Các cửa sổ S6 nằm trong [e3-windows.csv](performance/official-2026-12/e3-windows.csv) và [final-windows.csv](performance/official-2026-12/final-windows.csv).

[evidence.json](performance/official-2026-12/evidence.json) lưu môi trường, commit và SHA-256 của ZIP gốc. ZIP dữ liệu thô được giữ ở Output các notebook Kaggle private `cinema-phase2-<tên>-official`; kích thước khoảng 129 MB–1,2 GB mỗi phiên nên không được commit. Báo cáo dùng CSV đã lưu trong repository để tra cứu số liệu từng lượt.

### 6.3. Công cụ tái lập và tài liệu thiết kế

- [Hướng dẫn chạy k6, seed và runner](../../load-test/README.md).
- [Notebook Kaggle và các preset thí nghiệm](../../load-test/cinema-kaggle-cpu.ipynb).
- [Runner chạy nhiều phiên bản](../../load-test/run-matrix.py), [runner thu thập bằng chứng](../../load-test/run-baseline.py), [công cụ tổng hợp](../../load-test/summarize.py).
- [Kế hoạch và tiêu chí kết luận](ke-hoach.md), [kết quả đo gốc](ket-qua.md).
- [ADR-002: khóa](adr/002-kiem-soat-tranh-ghe.md), [ADR-003: cache](adr/003-cache-doc.md), [ADR-004: giới hạn tải](adr/004-rate-limiting.md), [ADR-005: mở rộng](adr/005-mo-rong-ngang.md), [ADR-006: idempotency](adr/006-idempotency-booking.md).
- [Hướng dẫn demo nginx, Prometheus và Grafana](demo-scale-observability.md), [stack scale](../../compose.scale.yaml), [overlay observability](../../compose.observability.yaml).
- [Kiểm tra ghế tranh chấp bằng SQL](../../load-test/verify-contention.sql), [kiểm tra deadlock](../../load-test/verify-deadlocks.sql), [kiểm tra E7 qua nhiều instance](../../load-test/local/verify-e7-multi-instance.ps1).

Khi tái lập, chọn đúng ref và workload, dùng database đo riêng, ghi lại dataset, cấu hình limiter/cache và thông tin môi trường. Các fixture chứa JWT được giữ local. Để trình bày stack giám sát local, thực hiện hướng dẫn trong tài liệu demo và tạo traffic trước khi quan sát dashboard.
