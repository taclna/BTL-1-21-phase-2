# ADR-004: Giới hạn tải (rate limiting / backpressure)

- Trạng thái: Accepted, chọn phương án 2 (giới hạn số request đồng thời)
- Ngày: 2026-11-15, chốt 2026-12-08
- Liên quan: [kế hoạch Pha 2 mục 7](../ke-hoach-thuc-nghiem.md#7-e3-rate-limiting--backpressure)

## Bối cảnh

Ở Pha 1, API nhận mọi request. Khi tải vượt khả năng xử lý, request xếp hàng ở thread pool của Tomcat và ở Hikari (10 connection). Khi đó latency của mọi request cùng tăng, kể cả health check. Hành vi này chưa được đo ở Pha 1; E3 đo bằng S6.

## Phương án

| | Phương án | Bảo vệ khỏi | Nhược |
|---|---|---|---|
| 1 | Không giới hạn (Pha 1) | — | Quá tải làm chậm tất cả |
| 2 | Giới hạn số request đang xử lý (semaphore trong filter), trả 429 khi đầy | Quá tải chung (availability) | Từ chối cả request hợp lệ; giới hạn tính theo từng instance |
| 3 | Token bucket theo user hoặc IP (ví dụ Bucket4j) | Một client gửi quá nhiều (lạm dụng, dò mật khẩu) | Không chống được quá tải do nhiều client; thêm thư viện |

## Quyết định

Dùng phương án 2 với **32 request đồng thời**, chờ tối đa **50 ms** rồi trả 429. Phương án 3 cho `POST /auth/login` và `POST /bookings` chưa làm.

Con số 32 đến từ lượt thử CP2 của phương án A: ở mức bền vững 1000 req/s, p95 khoảng 30 ms, tức khoảng 30 request đang xử lý cùng lúc. Cách tính đầy đủ nằm trong `application.yml`.

Số liệu (trung vị 3 lượt, mỗi cặp so với baseline cùng phiên, chi tiết ở [kết quả mục 5](../tong-hop-ket-qua-thuc-nghiem.md#5-e3-rate-limiting) và [mục 10](../tong-hop-ket-qua-thuc-nghiem.md#10-bản-ghép-phase-2-final)):

| Tải S6 | Bản | Request thành công/s | p95 request được nhận (ms) | 429 |
|---|---|---|---|---|
| 1500 req/s | Chỉ có E3 | 888 → 697 | 1180 → 237 | 43% |
| 2000 req/s | Chỉ có E3 | 891 → 674 | 1176 → 342 | 46% |
| 1500 req/s | `phase-2-final` (E3 cùng cache và các phần khác) | 826 → 1319 | 1246 → 135 | 7% |
| 2000 req/s | `phase-2-final` | 814 → 1446 | 1237 → 179 | 19% |

Giữ limiter vì nó giữ thời gian phản hồi ổn định khi quá tải. Giả thuyết ban đầu rằng số request thành công sẽ sụt khi không có limiter **không được xác nhận**: baseline chỉ chậm đi, còn E3 đo riêng làm số request thành công giảm 21–24%.

Ràng buộc:
- Filter nằm trong `config`, không chứa logic nghiệp vụ.
- Response 429 dùng error envelope chung, code `TOO_MANY_REQUESTS`, có header `Retry-After`.
- Miễn giới hạn cho `/actuator/health/**` để orchestrator vẫn kiểm tra được.
- Giới hạn chọn từ điểm bão hòa đo được, ghi rõ con số và lý do trong ADR khi chốt.

## Hệ quả

- Khi quá tải, một phần request hợp lệ nhận 429 và client phải thử lại theo `Retry-After`.
- Thời gian hồi phục sau spike không khác biệt rõ so với baseline.
- Limiter cũng chặn các đợt tăng ngắn, không chỉ quá tải kéo dài: khi 50 người cùng đặt một ghế (S1 50 VU), 2/3 lượt có 1–4 request nhận `429` thay vì `409`. Vẫn đúng một booking thắng ([kết quả mục 10](../tong-hop-ket-qua-thuc-nghiem.md#10-bản-ghép-phase-2-final)).
- Giới hạn 32 được chọn khi chưa có cache và chưa chỉnh lại cho bản ghép. Nếu đổi, cần chạy lại S6.
- Giới hạn tính theo từng instance, nên hai instance cho phép tổng cộng 64 request đồng thời.
