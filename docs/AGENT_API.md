# API cho agent

Chạy run-studio.sh với --cli, --project và đường dẫn dự án. Lệnh serve-mcp mở MCP stdio bằng JSON-RPC phân tách theo dòng. Client thực hiện initialize, notifications/initialized, tools/list rồi tools/call. CLI command gọi cùng service bằng tên có dấu chấm; tên MCP thay dấu chấm bằng dấu gạch dưới.

start-agent-mcp.sh mở trực tiếp server cho client MCP. Đối số thứ nhất là đường dẫn dự án; nếu bỏ trống, dùng dự án hành lang đi kèm.

Không có model ngôn ngữ giả lập trong studio. Model ngoài dùng MCP hoặc CLI và nhận dữ liệu/ảnh thật từ ứng dụng. Phiên bản model, token và giá không được tự suy ra.

## Vòng làm việc

1. scene_read lấy summary hoặc full source và revision.
2. entity_update, material_update, light_update, camera_set hoặc recipe_run sửa nguồn. Truyền expected_revision khi cần từ chối sửa trên nguồn cũ.
3. render_start tạo job từ snapshot. render_status đọc tiến độ. render_cancel hủy tác vụ native.
4. frame_observe trả PNG thực và metadata, đồng thời có thể crop ROI x/y/width/height theo pixel nguồn.
5. frame_pick ray-pick bề mặt qua camera đã tạo ra ảnh được giữ, trả entity/material/primitive và source_entity tại revision đó.
6. Tiếp tục sửa, render và quan sát. undo/redo hoàn tác theo transaction.

frame_pick xác định bề mặt giao đầu tiên của tia camera. Một pixel phản chiếu hoặc bóng đổ không được tuyên bố là đã quy nguyên nhân duy nhất cho vật thể hay đèn phía sau nó.

## Nhóm thao tác

Thiết bị: render_devices trả danh sách backend, CPU/GPU, chỉ số native, tên driver/device và lỗi dò nếu có. render_set hoặc settings của render_start/export_video nhận backend = auto, mitsuba, luxcore; device = auto, cpu, gpu, cuda:index hoặc opencl:index. Chỉ số lấy từ render_devices. CLI có lệnh devices và tùy chọn render --backend/--device. Windows dùng run-studio.cmd --cli và start-agent-mcp.cmd; Linux dùng các launcher .sh tương ứng. Lựa chọn GPU cụ thể không tự chuyển thành CPU khi lỗi.

Nguồn: scene_read, scene_validate, source_replace, source_merge, entity_add/update/remove/duplicate, material_add/update, light_add/update/remove, camera_set, environment_set, render_set, exports_set, selection_set.

Lịch sử: project_save, undo, redo. Hai lệnh undo và redo giữ nguyên tên trong CLI và MCP.

Chuyển động: timeline_set, timeline_key, timeline_clip. Model GLTF/GLB giữ clip/skin/morph; compiler tính pose tại thời điểm được yêu cầu.

Hình học: mesh_create nhận vertices/faces và UV/normal tùy chọn. model_import nhập GLB/glTF/OBJ. recipe_run chạy file Python build(scene) rõ ràng hoặc code được cung cấp, sau đó commit nguồn một lần.

Quan sát: render_start/status/list/cancel, frame_observe, frame_pick, reference_add, annotation_add.

Xuất: export_glb, export_video, project_bundle. physics_sweep truy vấn capsule FCL với hình học biên dịch. studio_capabilities mô tả thiết bị, renderer và thao tác thực tế.

Preset video lưu trong exports bằng video_width, video_height, video_spp, fps và duration. Mặc định video là 3840 × 2160, 256 samples, 30 fps và 15 giây. exports_set lưu preset; export_video dùng preset này khi không có override. settings.width, settings.height, settings.spp, settings.fps và settings.duration truyền cho export_video được ưu tiên cho lần xuất đó. Dự án thiếu ba trường video đọc fallback 4K/256 mà không tự ghi source.

Tool schemas đầy đủ được công bố từ tools/list. Các trường source và đơn vị được ghi trong VM_IMPLEMENTATION_CONTRACT.md.

## Khớp revision và bằng chứng

Mỗi ảnh giữ source.json, snapshot.json, frame.json, settings và output. Ảnh revision cũ được đánh dấu stale khi nguồn đổi. Camera chọn ảnh là camera của chính ảnh đó, không phải camera hiện tại sau một lần di chuyển.

Job có trạng thái queued, compiling, rendering, completed/completed_stale, cancelled hoặc failed. Không trả một ảnh có sẵn như kết quả của job mới. RenderManager tái sử dụng scene native cho thay đổi pose camera, nhưng mỗi frame đều bắn các tia mới. Sửa hình học/vật liệu hoặc đổi tài nguyên làm mất hiệu lực cache.

Các tác vụ nặng được xếp theo slot render trong cùng ứng dụng để giải phóng cache native trước khi một tiến trình export tải cảnh mới. CLI từ nhiều tiến trình độc lập vẫn cần người gọi phân bổ tài nguyên máy ảo.
