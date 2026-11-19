# Bản cập nhật Linux CPU và GPU v0.2

Gói Imaginery_Studio_Linux_GPU_Update_v0.2.0.zip cập nhật bản Linux portable đang có. Gói chứa mã ứng dụng mới, pyluxcore 2.11.2, thư viện native đi kèm, NVRTC 12.8.93 và plugin B-spline được biên dịch cho cả LLVM CPU lẫn CUDA. Python 3.12, Mitsuba 3.9.1 và Dr.Jit 1.5.0 được dùng từ bản portable hiện tại.

Bộ Linux portable đầy đủ hiện có đã được kiểm tra trên Linux x86-64, glibc 2.41 và CPU có AVX2/FMA3. Gói cập nhật dùng lại các thư viện native của bộ chạy này.

## Cài đặt

1. Đóng Studio.
2. Giải nén ZIP cập nhật vào một thư mục riêng.
3. Mở terminal tại thư mục vừa giải nén, chạy: sh install-update.sh /đường/dẫn/imaginery-studio
4. Mở lại Studio bằng run-studio.sh trong thư mục studio hiện tại.

Nếu đường dẫn chứa dấu cách, đặt toàn bộ đường dẫn giữa dấu ngoặc kép. Trình cài xác minh kích thước và SHA256 của từng tệp trước khi cập nhật. Những tệp bị thay thế được sao lưu trong .imaginery-updates/backups của bản cài hiện tại. Project, texture nguồn, geometry và thư viện asset không nằm trong danh sách thay thế.

Gói này là bản cập nhật runtime, nên cần có bản Linux portable trước đó. Bộ nội dung dùng chung Imaginery_Studio_Content_v0.2.0.zip được phát hành riêng, gồm đủ bảy project và nguồn tài nguyên.

## Chọn thiết bị

- Mitsuba CPU tiếp tục sử dụng LLVM và runtime CPU sẵn có.
- Mitsuba CUDA sử dụng GPU NVIDIA tương thích và plugin curve mới có đăng ký cuda_ad_rgb.
- LuxCore OpenCL sử dụng thiết bị OpenCL mà driver của GPU cung cấp; danh sách thiết bị được lấy trực tiếp trên máy chạy Studio.
- LuxCore CPU dùng đường PATHCPU để kiểm tra hoặc render bằng CPU.

Các thư viện trong gói không thay thế driver GPU của hệ điều hành. Studio báo thiết bị có thể phát hiện và lỗi khởi tạo cụ thể. Bản phát hành được biên dịch và kiểm tra trên máy ảo Linux CPU; không ghi nhận một GPU vật lý đã được chạy thử trong môi trường này.

## Khôi phục phiên bản trước

Tại thư mục gói cập nhật đã giải nén, chạy: sh install-update.sh /đường/dẫn/imaginery-studio --rollback

Lệnh kiểm tra checksum của bản đang cài và bản sao lưu trước khi khôi phục. Nếu một tệp ứng dụng đã được sửa tiếp sau khi cập nhật, lệnh dừng trước khi thay đổi tệp đó. Nội dung project và asset được giữ nguyên trong cả quá trình cài lẫn khôi phục.

## Nội dung kỹ thuật

UPDATE_MANIFEST.json ghi toàn bộ đường dẫn, kích thước, quyền truy cập và SHA256 của payload. Plugin giữ nguyên thuật toán, control point và bản sửa endpoint đã có; bản biên dịch mới đăng ký thêm biến thể CUDA. Việc đóng gói không giảm độ phân giải texture, số polygon hoặc số sample của project.

Giấy phép và metadata của pyluxcore, thư viện đi kèm và NVRTC được giữ trong runtime/python của bản cài. Những tệp CPU được thay thế trong lần cập nhật này được sao lưu cho chức năng rollback.
