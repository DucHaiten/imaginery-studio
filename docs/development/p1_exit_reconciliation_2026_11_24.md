# Đối chiếu điểm tiếp tục của P1

Ngày: 24/11/2026. Mục tiêu: IS-MASTER-2026-11-22-R1.

Nguồn được đọc: commit cdab317630d0365be85827812f81b2fa33445568, phiên bản v0.5.1-progress.15. Implementation ứng dụng: 71c2e05a8524a706628354ecf3732b7dd65aa390a663b6e780b905970bd7542b.

## Kết luận điều phối

Chỉ mục trước đợt này ghi active_phase=P1 và full_P1_complete=false, nhưng danh sách tiếp tục chỉ gồm R2, cổ/vai, mí, quang học mắt, giải phẫu và diễn xuất. Danh sách đó không nối từng việc với tiêu chí P1 còn mở hoặc ghi lý do ưu tiên nhánh độc lập.

Đây là chỗ thiếu liên kết trong điều phối phát triển. Nó không chứng minh rằng toàn bộ phần nhân vật đã làm là sai. Các năng lực, nguồn và bằng chứng của những mốc đó được giữ nguyên.

Kế hoạch gốc cho phép làm nhánh độc lập đủ điều kiện khi nhánh khác đang chờ. Quyết định hiện tại là ưu tiên xác nhận đường sử dụng P1 còn thiếu bằng chứng, rồi chọn lại công việc theo các phụ thuộc đã xác nhận. Không thêm điều kiện bắt mọi việc P2 đến P7 phải chờ toàn bộ P1.

## Những gì đã được chứng minh

Các bản ghi dưới đây là bằng chứng lịch sử của đúng implementation ghi trong từng tệp. Đợt đối chiếu này đọc tệp và mã nguồn; không chạy lại renderer hoặc xác nhận lại hình ảnh của chúng.

- [Lượt dựng phòng](../../evidence/continuous_room_v051/native_probe_attempt_b/audit-summary.json): ba chunk procedural, sửa mặt bàn 40 mm được giữ, bảo toàn đỉnh/mặt/UV không liên quan, từ chối sửa làm vướng cửa, dùng lại hình học khi đổi vật liệu/đèn/camera, pause rồi mở tiến trình mới và replay, bảy quan sát native, GLB đọc độc lập và dự án portable. Implementation của lượt này là 13ee595fe815dbd4322c20da2cf17d2a2d61ffe0fcb25c1e58d375d3b78dd902.
- [Consumer không gian](../../evidence/continuous_room_v051/space_probe/space-summary.json): 37 phần collider; cửa đóng chặn, cửa mở cho đi, tường chặn. Phép thử đường capsule lấy mẫu với bước tối đa 20 mm; có hai góc native. Phạm vi này không tự chứng minh navmesh hoặc chuyển động solver tổng quát.
- [Chẩn đoán trên phòng](../../evidence/native_diagnosis_v051/room_attempt_b/room-summary.json): 25 kiểm tra đạt cho thử geometry/material/light riêng, sửa đèn qua nguồn sở hữu, giữ sửa mặt bàn, dùng lại hai kết quả quan hệ và mở/xuất độc lập. Implementation là 1abfaa27e103770bdd5944cdb55557b1d76b9bfa0b37e5b7705d94bfe3314146.
- [Dùng lại trên bàn khác](../../evidence/native_diagnosis_v051/independent_desk_attempt_a/independent-summary.json): 20 kiểm tra đạt trên input riêng, giữ geometry/UV, sửa có phép đo rồi mở lại và đọc GLB. Cùng implementation của lượt chẩn đoán phòng.

## Điểm còn thiếu có căn cứ

[Bản mô tả lượt phòng](../../evidence/continuous_room_v051/README.md) và [tài liệu procedural room](../upgrade_v051/procedural_room_authoring.md) tách rõ probe kỹ thuật khỏi đường sản xuất thông thường. Workflow accepted của probe chỉ bao phủ bốn tiêu chí tự động trong hợp đồng của nó. Bản ghi giữ host_review_supplied=false và final_acceptance_supplied=false; trạng thái này không đóng toàn bộ P1.

[production_plan.py](../../app/imaginery/production_plan.py) đã có hợp đồng sản xuất qua TaskDriver: cấu trúc chỉnh được và sửa tay, quan hệ không gian, vật liệu/tài sản nguồn, bảy góc native hiện hành, hai review thật có danh tính, GLB độc lập, dự án portable và kiểm lại mục tiêu gốc. Chưa tìm thấy bằng chứng phòng đi trọn hợp đồng này trên implementation hiện tại. Đây là khoảng trống nghiệm thu đường sử dụng, chưa phải kết luận rằng các cơ chế tương ứng đều chưa được viết.

## Sáu điều kiện gốc phải đối chiếu

Mã P1-A01 đến P1-A06 trong development_control.json trỏ đúng sáu hành động first_slice của master_plan_contract.json, giữ nguyên nội dung nguồn.

- P1-A01: tạo phòng bằng recipe, giữ nguồn, ID bộ phận, camera và consumer. Bằng chứng cũ đã có; lượt thông thường hiện hành phải ghi các identity tương ứng.
- P1-A02: dừng ở khối thô, sửa một vùng thực và lưu checkpoint. Đối chiếu displacement đã nhận cùng phần ngoài phạm vi.
- P1-A03: tiếp tục chi tiết từ checkpoint vừa sửa, giữ sửa tay, ID và revision đúng. Không dựng một bản cảnh khác để thay thế.
- P1-A04: cho bàn xâm phạm cung mở cửa, quan sát kết quả đo và sửa qua nguồn hiện hành; kiểm collider/đường đi cùng hai góc đã nêu trong kế hoạch.
- P1-A05: đổi vật liệu rồi đổi đèn, ghi phần tính lại và phần dùng lại; thử giả thuyết rồi sửa một lỗi có phép đo. Dùng lại cơ chế diagnosis đã có.
- P1-A06: ngắt, đóng tiến trình, mở lại, tiếp tục và kiểm bản xuất bằng consumer độc lập. Kiểm portable source riêng với tiếp tục phiên tại chỗ; không tự thêm yêu cầu chuyển một phiên đang chạy sang máy khác.

P1-EXIT là điều kiện tổng hợp của pha: mọi thay đổi đến đúng source/consumer, giữ phần không phụ thuộc, tiếp tục từ checkpoint đã sửa. Đóng từng thao tác không tự thay cho bằng chứng chúng nối với nhau trong cùng đường sử dụng.

## Việc được chọn: P1-QUALIFY-01

Đầu vào là implementation hiện tại, recipe room và hợp đồng sản xuất thông thường đã có. Gọi task.create với profile procedural và recipe room, sau đó task.run cùng các thao tác chỉnh sửa, pause/reopen và consumer hiện hữu. Lưu receipt theo từng điều kiện P1, đúng source revision và implementation. Giữ nguyên các lần chạy cũ.

Điểm kết thúc hữu hạn là một bản ghi cho cả sáu hành động và P1-EXIT, cùng các final check/review nguyên gốc của task. Nếu một kiểm tra không đạt, lưu lỗi và chọn việc sửa đúng producer/consumer gây lỗi. Không dùng cờ producer_complete, file GLB tồn tại hoặc số test để tự đóng P1.

Đợt progress.16 chỉ hoàn tất đối chiếu và bộ kiểm điều phối. P1-QUALIFY-01 chưa chạy trong đợt này, vì vậy full_P1_complete vẫn false.

## Quan hệ với Ink và những phần đã làm trước

Hướng [Ink dùng chung nguồn](ink_surface_authoring_direction.md) được giữ: nguồn SDF hoặc mesh sinh preview splat và lưới chỉnh sửa; chi tiết bề mặt có miền ổn định. Ink chưa phải điều kiện bắt buộc trong exit P1 gốc. Sau lượt P1 thông thường, đầu việc INK-SOURCE-01 kiểm phần tích hợp còn thiếu bằng một đồ vật hữu hạn, dùng lại SurfaceDomain và nét sơn đã có.

R2 và nhân vật được giữ trong danh sách chờ có mã, tiêu chí và lý do. Chúng có thể được chọn lại khi đủ phụ thuộc hoặc có căn cứ cho nhánh độc lập. Các nghĩa vụ nền tảng GPU/Windows, solver tổng quát, topology tùy ý và sản phẩm cuối giữ phạm vi gốc, không bị cộng vào bài phòng hiện tại.
