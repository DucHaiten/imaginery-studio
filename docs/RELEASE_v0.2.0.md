# Imaginery Studio v0.2.0: Windows và GPU

Bản này bổ sung bộ chạy native cho Windows x64, lựa chọn thiết bị render trong giao diện/CLI/MCP và đường render GPU cho các thiết bị tương thích. Các MP4 thử nghiệm đã được gắn thành trình phát ngay trong README, gallery và release gốc.

## Tải và mở

- Windows: tải đủ các phần Imaginery_Studio_v0.2.0_Windows_x64.zip.part001 và các phần tiếp theo, file .zip.sha256 cùng Restore-Windows.cmd và Restore-Windows.ps1 vào một thư mục. Mở Restore-Windows.cmd để ghép, kiểm SHA256 và giải nén, rồi mở Imaginery-Studio/run-studio.cmd. Nếu gói chỉ có một ZIP, giải nén trực tiếp.
- Bộ Windows đầy đủ chứa Python, Node, LLVM, Qt, FFmpeg, renderer, thư viện native, cảnh khởi động và bảy dự án mẫu với mesh/texture nguồn. Dùng bản đã đóng gói không cần cài Python hoặc Visual Studio.
- Linux: tải Imaginery_Studio_Linux_GPU_Update_v0.2.0.zip để cập nhật bộ Linux 0.1.0 đã phát hành. Giải nén, chạy sh install-update.sh với đường dẫn thư mục Studio làm đối số. Trình cài kiểm checksum, sao lưu tệp bị thay và giữ nguyên dữ liệu dự án. Hướng dẫn đi kèm bản cập nhật.

## Chọn CPU hoặc GPU

Trong tab Render, chọn Render device rồi bấm Apply render settings. Preview, ảnh final và xuất video đều nhận lựa chọn đã lưu.

- NVIDIA tương thích: Mitsuba CUDA/OptiX.
- AMD, Intel và các GPU OpenCL tương thích: LuxCore PATHOCL.
- CPU: Mitsuba LLVM/Embree hoặc LuxCore PATHCPU.
- Automatic chọn từ kết quả dò runtime thực. Chọn GPU cụ thể thì lỗi thiết bị/driver được trả về, không âm thầm đổi sang CPU.

Metadata của từng frame ghi renderer, thiết bị, thiết lập thực thi, số mẫu và nguồn cảnh. Các BSDF giữa Mitsuba và LuxCore có ánh xạ khác nhau được ghi trong scene audit. Vật liệu tóc pigment của Mitsuba dùng backend Mitsuba; LuxCore không thay nó bằng một vật liệu khác mà không báo.

## Những thay đổi trong bản này

- Runtime, DLL native và launcher Windows riêng; khóa giao dịch, quản lý tiến trình con, đường dẫn công cụ và văn bản UTF-8 hoạt động theo hệ điều hành.
- Native curve plugin đăng ký cả LLVM và CUDA, giữ bản sửa endpoint, control point và hình học.
- LuxCore chạy trong tiến trình riêng để tránh xung đột allocator với các thư viện native khác.
- CLI có lệnh devices; render nhận --backend và --device. MCP có render_devices và schema cho lựa chọn thiết bị.
- MP4 dùng codec gốc và giữ nguyên checksum; thay cách nhúng trên GitHub để có trình phát.

## Kiểm chứng

Bộ đóng gói Windows chỉ được phát hành khi các kiểm tra native của chính bộ chạy đạt: khóa giao dịch đồng thời, Ink geometry, FCL, OIDN, B-spline endpoint, mở giao diện, phát hiện renderer, render PNG/EXR, recipe/hủy tác vụ và mã hóa/giải mã MP4. Kết quả nằm trong evidence/windows/report.json, kèm hệ điều hành và mã nguồn tại runtime/WINDOWS_BUILD.json.

Máy ảo Linux và runner Windows dùng trong đợt này không có GPU vật lý để đo tốc độ CUDA/OpenCL. Các đường GPU đã được triển khai, native CUDA được biên dịch, còn kết quả thực thi trên từng model GPU chưa được ghi là đã kiểm chứng. Hồ sơ CPU và kiểm tra backend được lưu riêng trong evidence/platform.

Các video và ảnh minh họa ban đầu giữ nguyên. Bản cập nhật nền tảng này không thay kết luận nghiệm thu về chất lượng Bodycam/GTA VI hoặc đối chứng năng lực model AI.

## Video minh họa gốc

Bồ nông đạp xe: 1920 × 1080, 24 fps, 3 giây.

https://github.com/user-attachments/assets/80aa3090-cef5-4d58-a20d-a29c03c55d45

Bờ biển: 960 × 540, 30 fps, 15 giây.

https://github.com/user-attachments/assets/8635753d-d00f-4182-a9e5-4e7ead3e2c96

Thao tác Studio: 1600 × 980, 8 fps, 58,25 giây.

https://github.com/user-attachments/assets/59ef12c8-98ec-4cf5-9838-6fef85d77f6c
