# Video R2 trong Imaginery Studio v0.3.0

## Phần đã triển khai

R2 dùng dữ liệu bề mặt 3D và camera để tìm vị trí tương ứng ở khung trước. Bộ tích lũy kiểm độ sâu, pháp tuyến, định danh đối tượng và vật liệu trước khi nhận lịch sử. Vùng mới lộ ra dùng dữ liệu của khung hiện tại.

Lịch sử giữ radiance tuyến tính trước bước lọc không gian. Đường video mặc định chạy OIDN một lần sau khi tích lũy lịch sử, rồi xuất ảnh ở độ phân giải render gốc. Ảnh đã lọc không được đưa ngược vào lịch sử. Phần triển khai CPU của R2DENOISE/R2TAA nằm trong [temporal.py](../app/imaginery/temporal.py), được gọi từ [đường xuất video](../app/imaginery/video.py).

R2UPSCALE chưa được triển khai trong v0.3.0. Vì vậy trạng thái chính xác là thiếu phần triển khai upscale, không phải một tính năng đã hoàn thành nhưng đang tắt.

## Runtime, dự án và tài nguyên

Gói cập nhật thay mã ứng dụng, đường xử lý video, launcher, công cụ và tài liệu. Các thư viện native trong runtime Windows/Linux v0.2.0 tiếp tục được sử dụng. Dự án, model, texture và tài nguyên trong bản cài được giữ nguyên.

Gói ZIP ứng dụng hiện phát hành được dựng từ commit 9c5af0148ecd8f5d41b487e2859077eaefeabcb9. SHA-256 của ZIP là a9a1aa23cdf6e0b477411bb1b62aed9ffdc59b78d9870f76d6579dd5daaa6ad1. Việc thêm video và cập nhật tài liệu không thay gói ZIP này hoặc tag v0.3.0.

Snapshot nguồn dùng để render các clip được ghi riêng trong báo cáo từng video. Snapshot render, commit ứng dụng đã kiểm tra trên Windows và commit tài liệu bổ sung là những mốc khác nhau; kết quả kiểm tra mỗi mốc được giữ đúng phạm vi của nó.

[Hướng dẫn cài và khôi phục](APPLICATION_UPDATE_v0.3.0.md) · [Kiểm thử Windows](../evidence/r2/windows-full-source-validation.json) · [Kiểm tra cùng ZIP trên Linux](../evidence/r2/linux-shared-package-validation.json)

## Hai video minh họa R2

Bồ nông: 1920 × 1080, 24 fps, 3 giây, 72 khung hình, source revision 5. Tổng 64 samples/pixel, chia cho bốn thời điểm phơi sáng.

https://github.com/user-attachments/assets/80d64ef1-d40d-4f5c-83ce-7be7e018565d

Bờ biển: 960 × 540, 30 fps, 14,2 giây, 426 khung hình, source revision 7, 32 samples/pixel, shutter bằng 0. Video dùng đúng 426 khung đầu đã render theo yêu cầu rút thời lượng, không nội suy hoặc lặp khung. Kế hoạch gốc 15 giây và checkpoint được giữ riêng.

https://github.com/user-attachments/assets/12e0e9ea-0d03-4daa-b08b-25a648582146

[Tải MP4 bờ biển](https://github.com/DucHaiten/imaginery-studio/releases/download/v0.3.0/Imaginery_Studio_Coast_R2_14p2s_30fps.mp4)

Báo cáo video đối chiếu các PNG nguồn, dữ liệu mẫu render native và từng khung MP4 giải mã. Cả hai clip dùng CPU trên Linux. Clip bờ biển gốc dùng 16 samples/pixel, còn bản R2 dùng 32; clip bồ nông gốc dùng hai thời điểm phơi sáng, bản R2 dùng bốn với cùng tổng 64 samples/pixel. Các clip đời trước được giữ trong [gallery](GALLERY.md) để đối chiếu.
