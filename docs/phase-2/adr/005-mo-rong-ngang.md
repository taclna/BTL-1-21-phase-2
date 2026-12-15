# ADR-005: Mở rộng theo chiều ngang

- Trạng thái: Proposed. Đã có số liệu phương án 1 và 2; phương án 3 chưa đo, nhóm chưa chốt
- Ngày: 2026-11-15
- Liên quan: [kế hoạch Pha 2 mục 10](../ke-hoach-thuc-nghiem.md#10-e6-nhiều-replica), [ADR-003](003-cache-doc.md), [ADR-004](004-rate-limiting.md)

## Bối cảnh

Hệ thống là một modular monolith triển khai một instance ([ADR-001](../../phase-1/adr/001-modular-monolith-3-tier.md)). API stateless (JWT, không session), nên về nguyên tắc có thể chạy nhiều instance sau một load balancer mà không tách microservice. Tính đúng khi đặt ghế dựa vào khóa và constraint ở PostgreSQL, nên không phụ thuộc vào số instance.

Môi trường đo là một máy Kaggle 4 vCPU, không có Docker. Thêm instance trên cùng máy chỉ có ý nghĩa khi mỗi instance được gán core riêng.

## Phương án

| | Phương án | Ưu | Nhược |
|---|---|---|---|
| 1 | Một instance (hiện tại) | Đơn giản nhất | Không chịu lỗi; công suất giới hạn ở một tiến trình |
| 2 | Hai instance + nginx, cache Caffeine riêng mỗi instance | Tăng công suất, chịu được một instance chết | Dữ liệu cũ giữa các instance đến khi hết TTL; giới hạn tải (ADR-004) tính theo từng instance |
| 3 | Hai instance + nginx + Redis dùng chung cho cache | Không có dữ liệu cũ giữa các instance | Thêm Redis phải vận hành; thêm latency khi đọc cache |

Không xét: tách microservice (SPEC 3.3), autoscaling.

## Quyết định (tạm thời)

Đo cả ba phương án trong E6 với CPU được ghim (xem kế hoạch mục 10). Kết luận chỉ áp dụng cho câu hỏi "hệ thống có mở rộng được khi thêm tài nguyên không", không suy ra công suất production.

Ràng buộc:
- Các instance khởi động lần lượt để Flyway chỉ chạy migration một lần.
- Chạy S1 qua nginx ít nhất một lượt để xác nhận không bán trùng ghế khi có nhiều instance.

## Số liệu E6

Đo ngày 9/12/2026 trên Kaggle, `phase-2-final`, S5 với rate limit tắt, qua nginx ở cả hai cấu hình, thứ tự 1 → 2 → 2 → 1 instance, mỗi cấu hình 2 phiên × 3 lượt. Chi tiết ở [kết quả mục 8](../tong-hop-ket-qua-thuc-nghiem.md#8-e6-nhiều-instance).

| Chỉ số | 1 instance | 2 instance |
|---|---|---|
| Throughput tối đa đạt được (req/s) | 1131 / 1076 | 1693 / 1588 |
| p95 ở 1250 req/s (ms) | 841 / 1413 | 43,9 / 65,8 |
| CPU của API ở 2000 req/s (% máy) | 25 (đúng 1 vCPU) | 43–44 |
| S1 qua nginx, 10/25/50 VU | — | Đúng một booking thắng ở cả 9 lượt, 0 deadlock |

- Throughput tối đa tăng khoảng **1,5 lần**, thấp hơn giả thuyết 1,6–1,9 lần.
- Máy Kaggle có 4 vCPU nhưng chỉ 2 core vật lý; API 2 dùng chung core vật lý với nginx và k6. Vì vậy hệ số 1,5 là cận dưới cho môi trường này, không phải giới hạn của ứng dụng.
- Instance khởi động lần lượt; chỉ instance đầu chạy Flyway và seeder Admin. Không có lỗi khởi động ở cả 5 phiên.

## Hệ quả

- Phương án 2 hoạt động: API stateless, nginx chia đều tải (API 1 nhận 51% request), tính đúng khi đặt ghế giữ nguyên vì dựa vào PostgreSQL.
- Chưa đo: cửa sổ dữ liệu cũ của Caffeine giữa hai instance (tối đa TTL 60 giây theo thiết kế), phương án 3 với Redis, và chênh lệch p95 giữa phương án 2 và 3. Code hiện chỉ có Caffeine.
- Rate limit, cache và Hikari đều tính theo từng instance: hai instance cho phép 64 request đồng thời và mở 20 connection tới PostgreSQL.
