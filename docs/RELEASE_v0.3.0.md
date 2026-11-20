# Imaginery Studio v0.3.0: xử lý ảnh giữa các frame video

Bản này cập nhật phần ứng dụng và đường xử lý video, dùng lại runtime Windows/Linux 0.2.0. Mục tiêu của thay đổi là giảm nhiễu thay đổi theo thời gian và nhấp nháy trong chuỗi render có chuyển động. Mã nguồn và gói cập nhật đã phát hành; các kết quả video được ghi riêng.

## Đường xử lý R2

R2 lấy dữ liệu hình học thật của cảnh để đối chiếu vị trí giữa frame hiện tại và frame trước. Bộ tích lũy dùng radiance tuyến tính thô, kiểm tra độ sâu, pháp tuyến, định danh đối tượng và vật liệu trước khi nhận lịch sử. Vùng mới lộ ra hoặc không có đối chiếu hợp lệ dùng dữ liệu hiện tại.

Đường video mặc định đưa kết quả tích lũy thời gian qua OIDN một lần để xử lý nhiễu không gian, sau đó mới chuyển sang ảnh hiển thị. Ảnh đã lọc không được đưa ngược vào bộ nhớ thời gian. Thiết lập spatial_iterations mặc định bằng 0; bộ lọc à-trous của R2 vẫn là tùy chọn riêng và không được dùng làm bộ giải nhiễu mặc định của clip phát hành.

R2UPSCALE chưa được triển khai trong v0.3.0. Các clip R2 được dựng ở độ phân giải render gốc; hiện chưa có đường render thấp rồi tái dựng lên độ phân giải cao bằng R2UPSCALE. [Phạm vi R2 đã triển khai](R2_VIDEO.md).

## Gói cập nhật

Imaginery_Studio_Application_Update_v0.3.0.zip dùng cho bản Windows x64 hoặc Linux x86-64 đã có Studio 0.2.0. Gói chỉ thay mã ứng dụng, launcher, công cụ và tài liệu. Runtime native, dự án và asset được giữ nguyên. Hướng dẫn cài, kiểm checksum và rollback nằm trong docs/APPLICATION_UPDATE_v0.3.0.md và README_UPDATE.md của ZIP.

Các backend CPU, NVIDIA CUDA/OptiX và LuxCore/OpenCL tiếp tục được giữ. Bản cập nhật này không bổ sung dependency pip hay biên dịch lại DLL của runtime 0.2.0. Kiểm tra Windows chạy trên chính runtime đã phát hành trước đó, với mã ứng dụng mới và cache kernel riêng. Helper native tăng tốc bộ lọc à-trous tùy chọn, thuộc phần ứng dụng và có mã nguồn/build receipt riêng; đường NumPy vẫn được giữ.

## Kết quả và hồ sơ

[Bản phát hành v0.3.0](https://github.com/DucHaiten/imaginery-studio/releases/tag/v0.3.0) có ZIP cập nhật, tệp SHA-256, mã nguồn theo tag, video bồ nông R2 3 giây và video bờ biển R2 14,2 giây. Phiên bản trước cùng clip gốc vẫn nằm ở các release 0.1.0 và 0.2.0 để đối chiếu.

Bồ nông R2: 1920 × 1080, 24 fps, 3 giây, 72 khung hình.

https://github.com/user-attachments/assets/80d64ef1-d40d-4f5c-83ce-7be7e018565d

Bờ biển R2: 960 × 540, 30 fps, 14,2 giây, 426 khung hình, 32 samples/pixel. Clip dùng đúng 426 khung đầu đã render; không nội suy hoặc lặp khung. Hồ sơ kế hoạch gốc 15 giây được giữ riêng và không được báo là đã hoàn tất.

https://github.com/user-attachments/assets/12e0e9ea-0d03-4daa-b08b-25a648582146

[Tải MP4 bờ biển](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Coast_R2_14p2s_30fps.mp4).

Gói ứng dụng hiện có được dựng từ commit 9c5af0148ecd8f5d41b487e2859077eaefeabcb9, SHA-256 a9a1aa23cdf6e0b477411bb1b62aed9ffdc59b78d9870f76d6579dd5daaa6ad1. Việc bổ sung video và tài liệu không thay gói ứng dụng hoặc tag đã phát hành.

APPLICATION_UPDATE_PACKAGE.json ghi hash payload và commit. APPLICATION_UPDATE_VALIDATION.json ghi kết quả numerical tests, guide/video native và xác nhận file runtime không bị thay. Các báo cáo clip ghi cấu hình đã render và kết quả thực tế; không lấy thành công của bước đóng gói làm bằng chứng cho chất lượng video.

Hồ sơ Windows/GPU và những giới hạn kiểm chứng phần cứng của bản 0.2.0 tiếp tục áp dụng. Bản 0.3.0 không tự xác nhận đã chạy trên GPU vật lý nếu báo cáo không có lần thực thi đó.
