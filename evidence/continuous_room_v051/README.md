# P1: cơ chế dựng, sửa và tiếp tục trên cảnh phòng

Mục tiêu gốc: IS-MASTER-2026-11-22-R1. Baseline GitHub: 4535cd9520ec06cc2edb669423f3aa37633c26b0. Đây là bằng chứng cho một phần cơ chế P1; full P1 acceptance và product acceptance đều chưa được cung cấp.

## Kết quả đã kiểm

- [302 ca hồi quy](final_validation/summary.json), gồm 242 ca kế thừa và 60 ca mới trong 22 module; không failure, error hoặc skip. App và test source giữ nguyên trong lượt chạy. [JUnit](final_validation/results.xml), [log](final_validation/pytest.log) và [đối chiếu nguồn sau chạy](final_validation/current-source-check.json).
- [Native attempt B](native_probe_attempt_b/audit-summary.json): ba chunk thật, góc bàn sửa 40 mm tại ba seam vertices, 21 vertices ngoài vùng sửa giữ nguyên, faces/UV giữ nguyên; hai chunk sau giữ nguyên byte lưới đã sửa. Edit chắn cửa bị từ chối, geometry và relations được tái dùng sau appearance edits, pause/reopen/replay không làm lặp hiệu ứng.
- Bảy native frames khớp source và hash. GLB được đọc độc lập; phần bàn có sai khác vị trí lớn nhất 39,984 nm, dưới ngưỡng 2 µm. Bản thử sai tọa độ 10 mm bị phát hiện. Gói dự án được chuyển vị trí, mở bằng interpreter mới và render lại; đủ 57 dependency files.
- [Space consumer](space_probe/space-summary.json): ba đường capsule lấy mẫu hữu hạn với bước tối đa 20 mm. Cửa đóng chặn; mở 95 độ cho đi hết 1,55 m; tường chặn đường cắt tường. Cả 37 collider parts được dùng. [Góc nhìn từ cửa](space_probe/outside-open-door.png) và [góc thấp](space_probe/low-table.png).

## Ảnh và phạm vi đánh giá

[Ảnh detail](native_probe_attempt_b/room-detail.png), [góc cận](native_probe_attempt_b/final-detail.png) và [ảnh từ gói đã chuyển thư mục](native_probe_attempt_b/portable-reopened.png) đều do native renderer tạo. Hai ảnh detail dùng 960 × 720, 128 spp, không denoise. [Ghi nhận sau khi xem ảnh](native_probe_attempt_b/host-final-observation.json) không cấp nghiệm thu chất lượng sản phẩm.

Probe generic khai báo bốn criteria tự động: structure, dependencies, geometry và required parts. workflow_status=accepted trong audit chỉ thuộc phạm vi đó. Session B vẫn needs_review, review=null, goal_status=not_assessed. Đường TaskDriver procedural riêng vẫn yêu cầu bảy native views và hai final reviewers; kiểm thử không tạo đánh giá cuối giả. [Ranh giới nghiệm thu](native_probe_attempt_b/qualification-boundaries.json).

## Lượt lỗi được giữ

[Attempt A](native_probe/observed-defects.json) giữ ảnh bệ cửa xuyên rèm và lỗi portable cache. [Phép đo rèm-bệ](native_probe/curtain-sill-diagnosis.json) xác nhận giao cắt; dịch rèm 40 mm trong phép thử tạo khoảng hở khoảng 29,48 mm. Recipe được sửa vị trí, giá đỡ và thêm quan hệ 10 mm từ blockout. Attempt B đo khoảng hở detail 49,481 mm. Compiler cũng đã được sửa để phục hồi cache chỉ còn PLY hoặc thiếu payload.

[Regression ban đầu](regression_previous/summary.json), [lượt phục hồi dependency](dependency-restoration.json), [rerun các lỗi được khoanh](regression_repaired/summary.json) và [attempt A superseded](validation_attempt_a/summary.json) không được cộng như các ca độc lập vào số 302. Các bản ghi có git_head của snapshot cục bộ phục hồi; source_baseline_commit mới là commit nền trên GitHub. File hashes và implementation hash là căn cứ đối chiếu đúng mã đã chạy.

## Dữ liệu giữ để đọc lại

[Manifest archive](retained-data-manifest.json) liệt kê các phần của archive chứa source, checkpoint, mesh, PNG, consumer output và receipt của cả hai native attempts cùng space probe, được khử trùng lặp theo SHA-256. Các raw EXR trung gian, lock và resource-state không dùng cho nghiệm thu ở đây được liệt kê là omitted trong index, không được nhận là bằng chứng raw-radiance hay 4K.

Chạy python3 tools/restore_continuous_room_evidence.py từ repo để xác minh mọi phần và nội dung; thêm --destination với thư mục mới để phục hồi các đường dẫn tương đối. Tool từ chối ghi đè bằng chứng khác đã có. Nó không tự sửa absolute session paths và không chứng nhận live-session relocation.

Mã và phạm vi public API ở [procedural room authoring](../../docs/upgrade_v051/procedural_room_authoring.md). Trạng thái công việc còn mở ở [execution index](../../docs/development/execution_index.json).
