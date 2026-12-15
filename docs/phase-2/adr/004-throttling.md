# ADR-004: Throttling khi quá tải

- Trạng thái: Accepted, chọn phương án 2 (throttling theo số request đang xử lý đồng thời)
- Ngày: 2026-11-15, chốt 2026-12-08, đổi tên 2026-12-13
- Liên quan: [kế hoạch Pha 2 mục 7](../ke-hoach-thuc-nghiem.md#7-e3-throttling)

## Bối cảnh

Ở Pha 1, API nhận mọi request. Khi tải vượt khả năng xử lý, request xếp hàng ở thread pool của Tomcat và ở Hikari (10 connection). Khi đó latency của mọi request cùng tăng, kể cả health check. Hành vi này chưa được đo ở Pha 1; E3 đo bằng S6.

## Tên gọi: throttling, không phải rate limiting

Bản trước của ADR này gọi E3 là "rate limiting / backpressure". Tên đó chưa đúng với cơ chế đã chọn, nên đổi thành **throttling**:

| | Throttling | Rate limiting |
|---|---|---|
| Bên thực hiện | Bên nhận (server) | Bên gửi (client, job) |
| Mục đích | Tự vệ khi quá tải, giữ chức năng chính | Không vượt hạn mức của dịch vụ khác |
| Cách làm | Đo tải; khi sắp quá tải thì từ chối (`429`/`503` kèm thời gian thử lại), giảm tính năng hoặc hoãn | Tự gửi đều, xếp hàng phía mình, không bị từ chối |

Phân biệt theo bài giảng "Thiết kế cho hiệu năng & chịu tải" và [Throttling pattern của Azure Architecture Center](https://learn.microsoft.com/en-us/azure/architecture/patterns/throttling): throttling là "giới hạn tài nguyên mà một instance, một tenant hoặc cả service được dùng", đặt trần và từ chối request khi vượt trần.

E3 khớp định nghĩa throttling:

- Filter chạy trong API, tức ở **bên nhận**.
- Thước đo tải là **số request đang xử lý**, bằng số permit đang dùng của semaphore; trần là 32 permit mỗi instance.
- Khi hết permit, request được hoãn tối đa 50 ms; quá thời gian đó thì nhận `429 TOO_MANY_REQUESTS` kèm `Retry-After`.
- `/actuator/**` được miễn để health check vẫn chạy khi quá tải.

Giới hạn theo số request mỗi giây cho từng client (token bucket, leaky bucket, như `limit_req` của nginx) cũng là một chiến lược throttling, chỉ khác thước đo tải: đếm request theo thời gian và theo người gọi, thay vì đếm request đang xử lý. Đó là phương án 3 dưới đây.

Tên kỹ thuật cũ được **giữ nguyên** vì đã dùng trong tag đo, notebook và evidence: tag `phase-2-ratelimit`, property `cinema.rate-limit.*`, biến môi trường `CINEMA_RATELIMIT_ENABLED`, metric `cinema.rate_limit.rejected` và `cinema.rate_limit.in_flight`, lớp `RateLimitConfig`. Chúng chỉ là tên định danh, cơ chế bên dưới là throttling như mô tả ở trên.

## Phương án

| | Phương án | Bảo vệ khỏi | Nhược |
|---|---|---|---|
| 1 | Không giới hạn (Pha 1) | — | Quá tải làm chậm tất cả |
| 2 | Throttling theo số request đang xử lý (semaphore trong filter), trả 429 khi đầy | Quá tải chung (availability) | Từ chối cả request hợp lệ; giới hạn tính theo từng instance |
| 3 | Throttling theo số request mỗi giây cho từng user hoặc IP (token bucket, ví dụ Bucket4j hoặc `limit_req` của nginx) | Một client gửi quá nhiều (lạm dụng, dò mật khẩu) | Không chống được quá tải do nhiều client; ngưỡng req/s cố định, không phản ứng khi request chậm đi |

## Quyết định

Dùng phương án 2 với **32 request đồng thời**, chờ tối đa **50 ms** rồi trả 429. Phương án 3 cho `POST /auth/login` và `POST /bookings` chưa làm.

Lý do chọn phương án 2 thay vì 3:

- Nút thắt khi quá tải là tài nguyên xử lý (thread, connection Hikari, CPU), và semaphore giới hạn trực tiếp tài nguyên đó.
- Trần đặt theo số request đang xử lý tự thích nghi với thời gian xử lý (định luật Little): khi request nhanh hơn, ví dụ nhờ cache, cùng 32 permit cho qua nhiều request mỗi giây hơn. Ngưỡng req/s cố định không làm được điều này.
- Trong môi trường đo, toàn bộ tải k6 đến từ một địa chỉ IP, nên giới hạn theo IP thực chất chỉ là một ngưỡng req/s chung.

Con số 32 đến từ lượt thử CP2 của phương án A: ở mức bền vững 1000 req/s, p95 khoảng 30 ms, tức khoảng 30 request đang xử lý cùng lúc. Cách tính đầy đủ nằm trong `application.yml`.

Số liệu (trung vị 3 lượt, mỗi cặp so với baseline cùng phiên, chi tiết ở [kết quả mục 5](../tong-hop-ket-qua-thuc-nghiem.md#5-e3-throttling) và [mục 10](../tong-hop-ket-qua-thuc-nghiem.md#10-bản-ghép-phase-2-final)):

| Tải S6 | Bản | Request thành công/s | p95 request được nhận (ms) | 429 |
|---|---|---|---|---|
| 1500 req/s | Chỉ có E3 | 888 → 697 | 1180 → 237 | 43% |
| 2000 req/s | Chỉ có E3 | 891 → 674 | 1176 → 342 | 46% |
| 1500 req/s | `phase-2-final` (E3 cùng cache và các phần khác) | 826 → 1319 | 1246 → 135 | 7% |
| 2000 req/s | `phase-2-final` | 814 → 1446 | 1237 → 179 | 19% |

Giữ throttling vì nó giữ thời gian phản hồi ổn định khi quá tải. Giả thuyết ban đầu rằng số request thành công sẽ sụt khi không có throttling **không được xác nhận**: baseline chỉ chậm đi, còn E3 đo riêng làm số request thành công giảm 21–24%.

Ràng buộc:
- Filter nằm trong `config`, không chứa logic nghiệp vụ.
- Response 429 dùng error envelope chung, code `TOO_MANY_REQUESTS`, có header `Retry-After`.
- Miễn giới hạn cho `/actuator/health/**` để orchestrator vẫn kiểm tra được.
- Giới hạn chọn từ điểm bão hòa đo được, ghi rõ con số và lý do trong ADR khi chốt.

Về mã trạng thái: `503 Service Unavailable` cũng phù hợp với trường hợp server tự từ chối vì quá tải, còn `429` thường gắn với việc một client vượt hạn mức. E3 giữ `429` vì đã chốt từ kế hoạch và mọi script k6 đo E3 tính `429` là từ chối hợp lệ; đổi mã trạng thái thì phải đo lại S6.

## Hệ quả

- Khi quá tải, một phần request hợp lệ nhận 429 và client phải thử lại theo `Retry-After`.
- Thời gian hồi phục sau spike không khác biệt rõ so với baseline.
- Throttling cũng chặn các đợt tăng ngắn, không chỉ quá tải kéo dài: khi 50 người cùng đặt một ghế (S1 50 VU), 2/3 lượt có 1–4 request nhận `429` thay vì `409`. Vẫn đúng một booking thắng ([kết quả mục 10](../tong-hop-ket-qua-thuc-nghiem.md#10-bản-ghép-phase-2-final)).
- Giới hạn 32 được chọn khi chưa có cache và chưa chỉnh lại cho bản ghép. Nếu đổi, cần chạy lại S6.
- Giới hạn tính theo từng instance, nên hai instance cho phép tổng cộng 64 request đồng thời. Nếu cần một trần chung cho mọi instance, có thể thêm throttling ở nginx (`limit_req`) như phương án 3; phần này chưa đo.
