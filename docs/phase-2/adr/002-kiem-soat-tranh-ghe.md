# ADR-002: Kiểm soát đồng thời khi đặt ghế

- Trạng thái: Accepted, chọn phương án B
- Ngày: 2026-11-15, chốt 2026-12-08
- Liên quan: [SPEC mục 9, 17](../../phase-1/SPEC.md), [contract Theater–Booking](../../phase-1/theater_booking_contract.md), [báo cáo E1](../bao-cao-phase-2.md), [kế hoạch Pha 2](../ke-hoach-thuc-nghiem.md)

## Bối cảnh

Tại thời điểm viết ADR (phương án A), `BookingService.createBooking` chống đặt trùng bằng ba lớp:

1. `lockShowtimeForBooking` → `ShowtimeJpaRepository.findByIdForUpdate` (`PESSIMISTIC_WRITE`, tức `SELECT ... FOR UPDATE`) trên **hàng suất chiếu**.
2. `existsByShowtimeIdAndSeatId` cho từng ghế, trả lỗi nếu ghế đã có người đặt.
3. Unique constraint `uq_booking_seat_per_showtime (showtime_id, seat_id)` ở PostgreSQL. Bước 0 của Pha 2 thêm hủy mềm, nên constraint này được thay bằng partial unique index `uq_active_showtime_seat ... WHERE released_at IS NULL` (SPEC 5.5). Ghế đã hủy được đặt lại, lịch sử vẫn giữ.

Lớp 1 cũng dùng để `ShowtimeService.cancel` không thể hủy suất trong lúc một booking đang commit.

Khóa đặt ở mức suất chiếu nên **mọi booking của cùng một suất chạy tuần tự**, kể cả khi hai khách chọn ghế khác nhau. Pha 1 chưa thấy tác động: ở 50 VU chỉ có khoảng 47 POST booking/giây và p95 POST khoảng 23 ms. Với một suất "hot" (phim mới công chiếu, mở bán đồng loạt), số giao dịch xử lý được trên một suất bị chặn bởi `1 / thời gian giữ khóa`. Các request chờ khóa vẫn chiếm connection Hikari (mặc định 10), nên có thể kéo chậm cả request đọc.

Pha 1 cũng chưa chạy kịch bản contention, nên chưa có bằng chứng đo cho tính đúng dưới tranh chấp.

## Các phương án

| | Phương án | Cách làm | Ưu | Nhược |
|---|---|---|---|---|
| **A** | Khóa ghi suất chiếu (hiện tại) | `FOR UPDATE` hàng `showtimes` → kiểm tra ghế → insert | Đơn giản, dễ chứng minh đúng, đã có test với hủy suất | Tuần tự hóa mọi booking của một suất |
| **B** | Khóa chia sẻ suất + unique constraint | Booking lấy `FOR SHARE` trên suất; insert ghế theo thứ tự `seat_id`; vi phạm unique → `409 SEAT_ALREADY_BOOKED`. Hủy suất vẫn dùng `FOR UPDATE` | Booking khác ghế chạy song song; vẫn chặn race với hủy suất | Tranh ghế được phát hiện bằng exception lúc flush; transaction thua phải rollback; cần sắp thứ tự insert để tránh deadlock |
| **C** | B + khóa theo ghế | Như B, thêm `pg_advisory_xact_lock` theo `(showtime_id, seat_id)` theo thứ tự tăng dần, rồi kiểm tra ghế trước khi insert | Song song theo ghế; người thua nhận 409 "sạch", không dựa vào exception | Thêm SQL đặc thù PostgreSQL; hash trùng chỉ làm tuần tự hóa thêm, không sai |
| D | `SERIALIZABLE` + retry | Không khóa tường minh, PostgreSQL SSI phát hiện xung đột, ứng dụng thử lại | Không cần suy luận về khóa | Lỗi `40001` phải retry; khó dự đoán latency; tùy chọn, chỉ làm nếu còn thời gian |

Phương án không xét: Redis lock hoặc hàng đợi. SPEC 3.3 loại khỏi phạm vi; thêm một hệ thống phụ không tương xứng với bài toán một database.

## Quyết định

Chọn **B**: booking lấy khóa `FOR SHARE` trên suất chiếu và dựa vào partial unique index để phát hiện ghế trùng. B đã có trong `phase-2-final`.

Số liệu E1 (trung vị 3 lượt, hai phiên theo thứ tự A→B→C / C→B→A, chi tiết ở [kết quả mục 3](../tong-hop-ket-qua-thuc-nghiem.md#3-e1-tranh-ghế)):

| Chỉ số | A | B | C |
|---|---|---|---|
| S2, POST p95 ở 100 booking/s (ms) | 2479 / 2639 | 16 / 26 | 21 / 20 |
| S2, booking/s hoàn thành khi gửi 200/s | 72 / 81 | 193 / 181 | 182 / 176 |
| S4, POST p95 ở 50 VU (ms) | 207 / 245 | 70 / 71 | 52 / 59 |
| S3, GET p95 ở 50 VU (ms) | 19,5 / 17,5 | 27,3 / 21,4 | 11,6 / 15,9 |

- Không phương án nào có vi phạm tính đúng theo bộ đếm k6 hay deadlock. `verify-contention.sql` chưa chạy sau các lượt chính thức.
- Mức bền vững trên một suất tăng từ khoảng 75 (A) lên khoảng 150 booking/s (B và C).
- B và C gần ngang nhau ở S2, nên chọn B theo quy tắc 3 dưới đây.

Đánh đổi đã chấp nhận: C tốt hơn B khi đặt nhiều ghế chồng nhau (S4), và ở S3 50 VU, GET p95 của B kém A rõ trong một phiên.

Quy tắc chọn đã đặt ra trước khi đo:

1. Phương án nào làm sai tính đúng (double-booking, thắng ≠ 1 trong contention, đặt được vào suất đã hủy) bị loại ngay.
2. Nếu B/C không cải thiện throughput hoặc p95 POST ở suất hot vượt độ dao động giữa các lượt của A, **giữ A** vì đơn giản hơn.
3. Nếu cải thiện rõ, chọn phương án đơn giản hơn trong số đạt yêu cầu (ưu tiên B hơn C).

## Ràng buộc chung cho mọi phương án

- Partial unique index `uq_active_showtime_seat` luôn giữ, là lớp bảo vệ cuối. Phương án A được đo trên schema đã có hủy mềm, nên A, B, C dùng cùng một schema.
- Vi phạm index này phải được tầng `data` chuyển thành lỗi nghiệp vụ `SeatAlreadyBookedException` và trả `409 SEAT_ALREADY_BOOKED` dạng JSON envelope (SPEC mục 9 bước 7–8).
- Không đổi chữ ký `ShowtimeModuleApi` theo hướng để Booking đọc bảng Theater. Nếu B/C cần khóa chia sẻ, Theater bổ sung method `lockShowtimeForBookingShared` (hoặc đổi implementation của method hiện có), Booking vẫn chỉ gọi qua interface.
- Integration test "đặt vé đồng thời với hủy suất" phải tiếp tục pass.

## Hệ quả

- Cần sửa trước các lệch contract Pha 1 (400 dạng chuỗi → 409 JSON) thì mới đo contention được.
- Booking khác ghế của cùng một suất chạy song song; hủy suất vẫn dùng `FOR UPDATE` nên vẫn chờ booking đang commit.
- Ghế phải được insert theo thứ tự `seat_id` để tránh deadlock. Thay đổi luồng này cần chạy lại S4.
- Giới hạn đã biết: ở 200 booking/s trên một suất, B không còn đạt ngưỡng p95 1000 ms trên máy đo 4 vCPU.
