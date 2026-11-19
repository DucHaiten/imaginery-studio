# Tải, phục hồi và mở Imaginery Studio

Kho: https://github.com/DucHaiten/imaginery-studio

Các file lớn được đặt tại trang Releases của kho. Mã nguồn và tài liệu đọc trực tiếp nằm trên nhánh chính. Ảnh và video xem nhanh nằm trong media/ và được dẫn từ GALLERY.md.

## Bản v0.2.0 cho Windows và GPU

Windows: tải các phần của Imaginery_Studio_v0.2.0_Windows_x64.zip cùng checksum, Restore-Windows.cmd và Restore-Windows.ps1 từ release v0.2.0. Mở Restore-Windows.cmd để ghép và giải nén, sau đó mở run-studio.cmd trong thư mục Imaginery-Studio. Gói đầy đủ chứa bộ chạy Windows, thư viện tài nguyên và bảy dự án. Hướng dẫn chi tiết ở WINDOWS.md.

Linux: dùng Imaginery_Studio_Linux_GPU_Update_v0.2.0.zip trên gói Linux 0.1.0 đã phục hồi. [Hướng dẫn cập nhật](LINUX_GPU_UPDATE.md) và trình cài trong gói giữ nguyên project/asset và có bản sao các tệp được thay để hoàn tác.

Ba phần Imaginery_Studio_Content_v0.2.0.zip.part001 đến .part003 trong release gốc là dữ liệu độc lập nền tảng cho quá trình dựng gói đầy đủ. Người tải bộ Windows đã đóng gói đầy đủ không phải tải thêm ba phần dữ liệu này.

## 1. Phục hồi gói Linux 0.1.0 gốc

Tải đủ các file Imaginery_Studio_VM_0.1.0_Linux_CPU.tar.gz.001 đến .015, SHA256SUMS, VOLUMES.json và Khoi_phuc_Studio.sh vào cùng một thư mục. Giữ nguyên tên file.

Tổng archive là 7.302.253.516 byte, khoảng 7,30 GB. Mỗi phần .001 đến .014 là 500 MB; phần .015 là 302.253.516 byte. SHA256 của archive sau khi ghép:

86912182b2acbce630defdeb1646603be6cf085da4df3519b24a0c9ae6725122

Trong terminal Linux tại thư mục đã tải, chạy sh Khoi_phuc_Studio.sh. Script ghép, đối chiếu hash và giải nén vào thư mục mới Imaginery_Studio_Phuc_Hoi; giữ nguyên các file đã tải. Để chỉ đối chiếu dữ liệu, chạy sh Khoi_phuc_Studio.sh --verify-only.

Phục hồi đầy đủ cần khoảng 18 GB trống ngoài 15 phần đã tải. Khi thiếu hoặc sai một phần, script nêu tên file. Script không ghi đè thư mục đích đã có.

Mở bằng sh Imaginery_Studio_Phuc_Hoi/Imaginery_Studio_VM/run-studio.sh.

Nền đã kiểm là Linux x86_64, glibc 2.41, CPU hỗ trợ AVX2/FMA3. Python, Node, LLVM, Mitsuba, Qt, OIDN và FFmpeg nằm trong gói. Với máy không có desktop, launcher dùng Qt offscreen; cửa sổ tương tác trực tiếp cần phiên X11 hoặc Wayland. Đây là bản Linux CPU.

## 2. Mở dự án bồ nông đạp xe

Tải Pelican_Bicycle_Imaginery_Project.zip và giải nén nội dung vào Imaginery_Studio_Phuc_Hoi/Imaginery_Studio_VM/projects/07_pelican_bicycle/. File project.json phải nằm ngay trong thư mục đó.

Từ thư mục Imaginery_Studio_VM, chạy ./run-studio.sh --project projects/07_pelican_bicycle.

ZIP này là source revision 5, chứa hình học, vật liệu, timeline và recipe dùng cho clip cuối. Dự án không nằm trong 15 phần archive ứng dụng đã đóng trước đó. Pelican_Bicycle_Imaginery_3s.mp4 là kết quả 1920 × 1080, 24 fps, đúng 3 giây. Pelican_Bicycle_Imaginery_Frame.png là frame đầu của clip.

## 3. Chỉnh và xuất

Chọn đối tượng trong Scene hoặc bấm lên ảnh render; dùng Inspector để chỉnh, Apply để ghi thay đổi và Undo/Redo để quay lại. Timeline giữ keyframe. Tab Recipes cho phép mở, sửa và chạy recipe Python vào cùng nguồn cảnh.

Tab Render đặt độ phân giải và samples. Nhóm Export có PNG/EXR, GLB, ZIP dự án và MP4 timeline. Thông số video được lưu riêng với preview và ảnh final. Hướng dẫn từng mục ở RUNNING.md.

CLI đọc cảnh bằng ./run-studio.sh --cli --project projects/07_pelican_bicycle state. MCP stdio mở bằng ./run-studio.sh --cli --project projects/07_pelican_bicycle serve-mcp. Tài liệu AGENT_API.md mô tả lệnh sửa cảnh, render, nhận ảnh, pick, import và export.

## 4. Hồ sơ và bằng chứng

GALLERY.md dẫn tới sáu ảnh cảnh, ảnh bồ nông, video thao tác Qt, clip bờ biển và clip bồ nông. File BUILD.json giữ hash mã ứng dụng và những frame canonical của bản 0.1.0. RELEASE_STATUS.json ghi các mục đã kiểm và các mục chưa được nghiệm thu.

Bản sao tài liệu đọc trên GitHub trong docs/design/ thay ảnh tham khảo nhúng bằng liên kết gốc. Các file đó được ghi rõ là bản đọc dẫn liên kết. Tài liệu thiết kế gốc nguyên byte cùng hash nằm trong gói tài liệu phát hành và trong archive đầy đủ theo đường dẫn governance/baseline/. Các HTML Imaginery v1.5 gốc được giữ trong archive tài liệu riêng của đợt chuyển lên GitHub.

Các phép kiểm chức năng đã lưu không xác nhận đạt toàn bộ 107 bước, chất lượng hình ngang Bodycam/GTA VI hoặc lợi thế model A/B/C. Đợt chuyển lên GitHub đầu tiên không chạy thêm bộ test hay tạo lại ảnh/video; đợt nâng cấp v0.2.0 có kiểm tra platform/backend riêng được lưu cùng gói.
