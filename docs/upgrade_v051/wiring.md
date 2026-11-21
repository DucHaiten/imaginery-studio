# Nối quy trình v0.5.1

Ngày cập nhật: 22/11/2026. Đây là mã phát triển v0.5.1. Hồ sơ từng mối nối và mức kiểm thực tế nằm trong `wiring_implementation.json`. Phạm vi gốc và tiêu chí chất lượng được giữ nguyên.

Đã có 14 route công khai mới. Một task sáu bước đã chạy xuyên suốt từ mesh qua render CPU, normalize, atlas tới xuất và đọc GLB; gọi lại task không tạo attempt mới. Nhóm hồi quy chính đạt 337 pass và 41 skip trên Linux; nhóm producer cuối đạt 18 pass; sau sửa metadata đơn vị/hệ trục, nhóm kiểm liên quan đạt 59 pass và 3 skip. Các nhóm có bài trùng nhau. Receipt, source hashes và từng batch nằm trong `evidence/wiring/validation.json`.

Full portrait vẫn có một case thất bại tại `bind_outer_layer`: 79 tam giác diện tích 0 sau Float32. Cùng fixture ở mã trước khi nối đã thất bại với 70 cặp tự giao. Body-contact stage chạy được và giữ vùng được bảo vệ, còn consumer dựng mép áo chưa qua mesh gate. Case này được ghi riêng, không nằm trong số pass. Source bàn giao giữ nguyên thuật toán consumer trước thử nghiệm; các bản thử chưa đạt được giữ ngoài code bàn giao.

## Điều phối và đường gọi chung

Lệnh chỉnh sửa từ desktop đi qua `StudioService.call`, giữ `expected_revision`. Service ghi operation proof và recording, còn ProjectStore giữ một transaction nguồn. CLI, MCP và UI cùng sử dụng đường gọi này.

`task.run` gọi TaskDriver trước. Khi tác vụ cần tiếp tục và đã có host cấu hình, coordinator nhả khóa TaskDriver rồi gọi TaskContinuation. Host tiếp tục cùng task, loop, journal, ngân sách và ACK. Gọi lại không tự cấp ngân sách mới và không lặp lại action chưa xác định kết quả. ContextVar phân biệt lệnh `task.run` do chính continuation gọi để tránh khởi tạo một continuation lồng nhau.

`task.configure_host` nhận `auto_continue` và `continuation_budget`. Host vẫn là process được cấu hình tường minh. Cơ chế vận chuyển không tự cung cấp một mô hình AI hay khả năng đánh giá ảnh.

Hai chữ ký ngữ nghĩa đã được nối vào planner: `geometry.intersections` nhận arrays tam giác được cung cấp; `reference.calibrate` nhận control points và camera seed, trả camera cùng RMS thật của route. Hợp đồng giữ type, shape, units, frame, subject và implementation dependencies. Các route khác vẫn dùng hợp đồng hiện có, không tự nhận chữ ký ngữ nghĩa từ tên hàm.

## Producer và consumer

- `depth.reconstruct` chạy estimate, kiểm hệ tọa độ, kích thước và scale, rồi đưa depth vào surface chỉnh sửa được. Mặc định đòi scale metric ở cả depth và camera. Chế độ cho phép assumed phải được yêu cầu rõ, và provenance giữ riêng hai trạng thái scale.
- `reconstruction.portrait` gọi body-contact ở đúng giai đoạn garment support trước khi bind lớp ngoài. Receipt giữ kết quả đo topology, vùng được bảo vệ, khoảng hở và identity liên quan. Kết quả này chưa thay thế kiểm ảnh native hay chất lượng chân dung.
- `media.speech_to_face` chạy speech, đọc alignment cùng audio hash/sample clock rồi dựng performance của target. Dữ liệu trung gian được đăng ký trong cùng source proposal và chỉ commit nguồn một lần khi các stage hoàn tất.
- `face.compose_body` gắn face performance với native actor trên cùng rest mesh và rig. Morph delta được áp dụng trước skin. Snapshot và GLB dùng chung composition, kiểm phần active/protected và đồng hồ motion. Active composition thuộc scene timeline; motion alternatives giữ clip riêng.
- `space.create_world` nhận layout đã commit hoặc chạy một producer space được chỉ định. Sau khi đo connectivity, nó tạo world từ scene hiện tại, giữ `source_basis` và đóng owner nếu nguồn thay đổi trong lúc tạo.
- `media.project_3d`, `media.normalize_frames`, `media.vector_clip` đã được đăng ký ở dispatcher, schema CLI/MCP và capability registry. Cả ba giữ manifest, rational clock, asset closure và revision. Projection dùng alpha native; normalize giữ ảnh nguồn và anchor; vector clip giữ nguồn vector chỉnh sửa được. Atlas và alpha film có phép mở lại dữ liệu.

## Ảnh kiểm và sửa nguyên nhân

`production.review_context` cung cấp manifest hiện tại, view/check bắt buộc và image handle có SHA-256. `production.review_image` đọc từng trang byte gốc, kiểm membership, hash và định dạng ảnh. Host có thể đọc đủ ảnh qua các handle này rồi gửi observation bằng route review hiện có. Thiếu ảnh hoặc thiếu reviewer vẫn còn nghĩa vụ kiểm.

`verification.repair_from_diagnosis` chỉ ánh xạ một transform đã được probe và đo lại vào work item `entity.update` đang tồn tại của causal gate. Nó giữ nguồn Diagnosis, receipt thử và checks gốc. `verification.repair` so `expected_event_hash` ngay trong khóa ghi; lịch sử đã thay đổi thì trả `requires_reassessment`. Sau khi sửa, vòng kiểm vẫn phải chạy lại các check và consumer liên quan.

## Runtime GPU

`actor.deformation` chọn CPU, D3D12 hoặc WARP cho native actor. Adapter chuyển N×4 influence thành CSR, giữ mọi influence và identity rest/pose. `normal_policy=skin` giữ normal từ phép biến đổi skin; `geometry` dùng normal dựng lại từ triangle gather. Yêu cầu native trên hệ điều hành không hỗ trợ trả lỗi, không thay bằng CPU.

`gpu.preview` biên dịch snapshot thành request raster với camera, transform, material và semantic token của từng part. Profile hiện hỗ trợ geometry tam giác tĩnh tại thời điểm snapshot, vật liệu hữu hạn và directional GGX. Nó lưu kết quả preview riêng. Các hiệu ứng ngoài profile cần đường render hiện có. `prepare_only` chỉ ghi request đã kiểm đầu vào, không tạo bằng chứng GPU đã chạy.

`gpu.queue` dùng profile `u32_work_items_v1`: ID ổn định, một giá trị uint32, active flag, rồi copy, cộng modulo hoặc XOR. Consumer kiểm stable order, coverage và byte dự trữ. Queue này là bộ xử lý work item số nguyên.

Capability lookup của queue dùng đơn vị `1` và frame `none`. Các route review/scope và preview có metadata riêng cho dữ liệu của chúng. Bộ kiểm xác nhận lookup đúng được resolve và đơn vị không khớp bị từ chối; các route dữ liệu này không còn nhận mặc định mét từ prefix chung.

Windows assembly đã nối transport builder cùng deformation và raster. Stage v0.5.1 dựng cả ba worker từ cùng source, giữ baseline/candidate identity và sáu file exe/receipt. Package phục hồi đúng byte đã kiểm. Chi tiết platform và physical GPU gate nằm trong `qualification.md`.

## Scope và bằng chứng

`verification.bind_scope` bắt đầu từ toàn bộ 1.354 yêu cầu cùng 217 phụ thuộc ngoài được giữ từ nguồn. Mỗi binding cần definition hash gốc, producer, local checks, final consumer và ánh xạ đầy đủ assertion/domain. Adapter từ chối operation không tồn tại, liên kết tới kết quả chưa được tạo và việc làm yếu yêu cầu nguồn.

Kế hoạch được giữ theo SHA-256 trong project history và có thể tiếp tục bằng `plan_id`. `create_loop` chỉ tạo VerificationLoop khi toàn bộ binding đã được admission. Trạng thái `ready` xác nhận cấu trúc kế hoạch; kết quả thực thi và nghiệm thu được suy ra riêng từ receipt hiện hành.

Các bài kiểm adapter có ba loại bằng chứng: gọi native CPU và consumer thực, kiểm cơ chế bằng fixture có giới hạn, và bài phụ thuộc Windows/GPU. Số pass của hai loại đầu không thay thế các bài Windows bị skip hoặc full-scope qualification. JUnit và hash nguồn của đợt kiểm chung được giữ cùng hồ sơ cập nhật.
