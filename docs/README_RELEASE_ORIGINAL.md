# Imaginery Studio VM

Studio 3D chỉnh sửa được, chạy và render bằng CPU trên máy ảo Linux. Bản này kết hợp quy trình nguồn có revision của Imaginery với hình học trước bước pixel hóa của Ink, renderer native Mitsuba và giao diện Qt.

Mở bằng run-studio.sh. Mọi runtime và tài nguyên mẫu nằm trong gói. Hướng dẫn thao tác ở docs/RUNNING.md. API cho agent ở docs/AGENT_API.md. API recipe ở docs/RECIPE_API.md.

## Làm việc trong studio

Chọn một trong sáu dự án: hành lang, phòng ban ngày, khu motel ban đêm, rừng, bờ biển, chân dung và vật liệu. Scene là hình học 3D thật: có thể đổi camera, ánh sáng, vật liệu, cấu trúc cửa, model và animation. Ảnh tham khảo nằm trong panel riêng.

Inspector, recipe Python, CLI và MCP cùng sửa nguồn project.json. Các thay đổi tạo revision và có undo/redo. Mỗi ảnh render giữ snapshot nguồn, camera, tham số và thời gian thực thi để agent có thể đọc ảnh, crop theo pixel, chọn đúng bề mặt và sửa lại nguồn.

Preview và final dùng cùng renderer. Preview giảm độ phân giải và số mẫu được công khai trong giao diện. Final xuất PNG và radiance EXR tuyến tính ở độ phân giải yêu cầu. GLB giữ hình học/vật liệu; ZIP dự án giữ nguồn và tài nguyên; MP4 render timeline theo từng frame. Motion blur video tính cảnh tại nhiều thời điểm rồi tích lũy ánh sáng tuyến tính.

## Phần được tái sử dụng

Ink cung cấp các công cụ hình học đã pin nguồn; studio lấy mesh trước bước tạo pixel. Mitsuba/Dr.Jit/Embree tính ánh sáng CPU. Qt cung cấp giao diện. OIDN khử nhiễu. FFmpeg/x264 mã hóa video. Poly Haven và các tác giả model cung cấp asset có giấy phép. Nguồn, phiên bản, giấy phép và hash được ghi trong vendor/, assets/library/ và runtime/.

Phần triển khai trong app/imaginery gồm nguồn có giao dịch, command service, compiler snapshot, liên kết hình học cửa, trường vật liệu cùng seed, nhập và đánh giá animation, picking theo ảnh được giữ, bộ quản lý render, timeline, recipe, xuất file và giao diện.

## Trạng thái nghiệm thu

Ứng dụng dùng CPU trong máy ảo đã được kiểm tra thực. Không yêu cầu RTX4090. Gói là Linux x86_64, nền glibc 2.41 đã kiểm tra. Máy ảo không có desktop dùng Qt offscreen; cùng giao diện được điều khiển bằng QTest.

Báo cáo chức năng và artifact nằm trong evidence/. Workflow gốc 107 bước được giữ nguyên trong governance/baseline; hồ sơ đích VM ghi riêng. Chưa có cơ sở kết luận toàn bộ mục tiêu ảnh ngang Bodycam/GTA VI hoặc lợi thế model trong vòng A/B/C đã đạt. Phiên bản này cung cấp studio chạy được và kết quả thực để đánh giá những mục tiêu đó.

Video thao tác Qt trong evidence/ui/functional-walkthrough.mp4 gồm 466 frame ở 8 fps, dài 58,25 giây. Clip ghi sửa cảnh, undo, chạy recipe, timeline, render, xuất và mở lại dự án thử. PNG đầu vào và kết quả đối chiếu RGB sau giải mã được giữ cùng báo cáo của lượt quay.
