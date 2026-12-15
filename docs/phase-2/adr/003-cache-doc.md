# ADR-003: Cache dữ liệu đọc

- Trạng thái: Accepted, chọn phương án 2 (Caffeine) cho một instance
- Ngày: 2026-11-15, chốt 2026-12-08
- Liên quan: [kế hoạch Pha 2 mục 6](../ke-hoach-thuc-nghiem.md#6-e2-cache-đọc), [SPEC mục 17, 21](../../phase-1/SPEC.md)

## Bối cảnh

Pha 1 cố ý không cache để có baseline trung thực (SPEC 21). Phần lớn tải theo SPEC 16 là đọc: danh sách phim, lịch chiếu, trạng thái ghế. Phim, lịch chiếu và sơ đồ ghế ít thay đổi và chỉ Admin sửa được. Trạng thái ghế đã đặt thì đổi theo từng giao dịch.

Pha 1 chưa tìm ra điểm bão hòa. Bằng chứng cho quyết định này đến từ S5 trong E2.

## Phương án

| | Phương án | Ưu | Nhược |
|---|---|---|---|
| 1 | Không cache (Pha 1) | Không có dữ liệu cũ, đơn giản | Mọi request đọc đều xuống DB |
| 2 | Caffeine trong tiến trình, qua Spring Cache | Nhanh nhất, không thêm hạ tầng | Mỗi instance có cache riêng; dữ liệu cũ giữa các instance (E6) |
| 3 | Redis dùng chung, qua Spring Cache | Nhất quán giữa các instance | Thêm hạ tầng, thêm một lượt đi qua mạng |

Phương án 2 và 3 dùng cùng annotation, chỉ khác `spring.cache.type`, nên chuyển đổi được mà không sửa code nghiệp vụ.

## Quyết định

Dùng phương án 2: Caffeine, mỗi cache tối đa 5000 mục, TTL 60 giây. Phương án 3 chỉ có ý nghĩa khi có nhiều instance nên thuộc E6 và chưa được đo.

Số liệu E2 (trung vị 3 lượt, cùng phiên, chi tiết ở [kết quả mục 4](../tong-hop-ket-qua-thuc-nghiem.md#4-e2-cache-đọc)):

| Chỉ số | Không cache | Caffeine |
|---|---|---|
| S5, tải bền vững tối đa (req/s) | 1000 (750–1000) | 1500 (1250–1500) |
| S5, p95 ở 1000 req/s (ms) | 77,7 | 5,5 |
| S5, CPU của DB ở 1000 req/s | 23,4% | 4,6% |
| S3, throughput ở 50 VU (req/s) | 467 | 474 |

Hit ratio của `theater-schedules` và `theater-showtimes` trong S5 khoảng 97%.

Ràng buộc:
- Chỉ cache dữ liệu phim, lịch chiếu và snapshot suất kèm sơ đồ ghế. Không cache ghế đã đặt và booking.
- Mỗi module cache và xóa cache dữ liệu của chính mình, ở tầng business, trên method ghi tương ứng.
- TTL làm lưới an toàn, không thay cho việc xóa cache khi ghi.
- Phải có test xác nhận dữ liệu mới hiển thị ngay sau khi Admin ghi (một instance).

## Hệ quả

- Tải đọc bền vững tăng và DB nhàn hơn nhiều. Ở tải thường (S3, 50 VU) lợi ích nhỏ.
- Khi chạy nhiều instance, instance không thực hiện thao tác ghi có thể trả dữ liệu cũ tối đa bằng TTL 60 giây. Cửa sổ này chưa được đo (E6).
- Từ 2000 req/s, CPU cả máy gần cạn và k6 chiếm khoảng 45%, nên chưa biết trần thật của bản có cache.
