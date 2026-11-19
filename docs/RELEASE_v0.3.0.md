# Imaginery Studio v0.3.0: xử lý ảnh giữa các frame video

Bản này cập nhật phần ứng dụng và đường xử lý video, dùng lại runtime Windows/Linux 0.2.0. Mục tiêu của thay đổi là giảm nhiễu thay đổi theo thời gian và nhấp nháy trong chuỗi render có chuyển động. Mã nguồn, thiết lập và bằng chứng của từng clip được phát hành cùng kết quả.

## Đường xử lý R2

R2 lấy dữ liệu hình học thật của cảnh để đối chiếu vị trí giữa frame hiện tại và frame trước. Bộ tích lũy dùng radiance tuyến tính thô, kiểm tra độ sâu, pháp tuyến, định danh đối tượng và vật liệu trước khi nhận lịch sử. Vùng mới lộ ra hoặc không có đối chiếu hợp lệ dùng dữ liệu hiện tại.

Đường video mặc định đưa kết quả tích lũy thời gian qua OIDN một lần để xử lý nhiễu không gian, sau đó mới chuyển sang ảnh hiển thị. Ảnh đã lọc không được đưa ngược vào bộ nhớ thời gian. Thiết lập spatial_iterations mặc định bằng 0; bộ lọc à-trous của R2 vẫn là tùy chọn riêng và không được dùng làm bộ giải nhiễu mặc định của clip phát hành.

## Gói cập nhật

Imaginery_Studio_Application_Update_v0.3.0.zip dùng cho bản Windows x64 hoặc Linux x86-64 đã có Studio 0.2.0. Gói chỉ thay mã ứng dụng, launcher, công cụ và tài liệu. Runtime native, dự án và asset được giữ nguyên. Hướng dẫn cài, kiểm checksum và rollback nằm trong docs/APPLICATION_UPDATE_v0.3.0.md và README_UPDATE.md của ZIP.

Các backend CPU, NVIDIA CUDA/OptiX và LuxCore/OpenCL tiếp tục được giữ. Bản cập nhật này không bổ sung dependency pip hay biên dịch lại DLL của runtime 0.2.0. Kiểm tra Windows chạy trên chính runtime đã phát hành trước đó, với mã ứng dụng mới và cache kernel riêng. Helper native tăng tốc bộ lọc à-trous tùy chọn, thuộc phần ứng dụng và có mã nguồn/build receipt riêng; đường NumPy vẫn được giữ.

## Kết quả và hồ sơ

Release hoàn chỉnh gồm source ZIP, gói cập nhật ứng dụng, clip bồ nông 3 giây, clip bờ biển 15 giây và các báo cáo đi kèm. Phiên bản trước cùng clip gốc vẫn nằm ở các release 0.1.0 và 0.2.0 để đối chiếu.

APPLICATION_UPDATE_PACKAGE.json ghi hash payload và commit. APPLICATION_UPDATE_VALIDATION.json ghi kết quả numerical tests, guide/video native và xác nhận file runtime không bị thay. Các báo cáo clip ghi cấu hình đã render và kết quả thực tế; không lấy thành công của bước đóng gói làm bằng chứng cho chất lượng video.

Hồ sơ Windows/GPU và những giới hạn kiểm chứng phần cứng của bản 0.2.0 tiếp tục áp dụng. Bản 0.3.0 không tự xác nhận đã chạy trên GPU vật lý nếu báo cáo không có lần thực thi đó.

## Trạng thái bản nháp

Đây là nội dung chuẩn bị cho release. Bản nháp chưa được xuất bản cho đến khi các kiểm tra nguồn, clip mới và file giao đều có bằng chứng hoàn thành. Các số đo và liên kết clip cuối sẽ được chốt theo artifact thực tế.
