# Cập nhật Imaginery Studio v0.3.1

Imaginery_Studio_Application_Update_v0.3.1.zip cập nhật ứng dụng trên Studio v0.2.0 hoặc v0.3.0 đã cài. Cùng một gói dùng cho Windows x64 và Linux x86-64; có thể cài lại trên v0.3.1. Trình cài lấy phiên bản trực tiếp từ mã ứng dụng và đối chiếu với manifest, receipt, tên archive và commit nguồn.

## Windows

Đóng Studio, giải nén gói cập nhật vào một thư mục riêng và mở Install-Application-Update.cmd. Nhập đường dẫn đến thư mục Studio có run-studio.cmd. Trình cài dùng Python 3.12 đi kèm bản Studio đó.

Có thể chạy Install-Application-Update.cmd "D:\Imaginery-Studio" trong terminal. Thêm --check-only để kiểm phiên bản, dependency và checksum trước khi cài. Sau khi cài thành công, mở run-studio.cmd của bản Studio hiện tại.

PowerShell dùng Install-Application-Update.ps1 với -Studio, -CheckOnly hoặc -Rollback. Launcher CMD không yêu cầu đổi execution policy.

## Linux

Bản Linux cần có runtime v0.2.0. Đóng Studio, giải nén gói cập nhật riêng, rồi chạy sh install-application-update.sh "/đường/dẫn/Imaginery-Studio". Thêm --check-only để chỉ kiểm điều kiện cài. Mở run-studio.sh sau khi cập nhật.

## Nội dung cập nhật

Bản v0.3.1 sửa đường giảm nhiễu video, bổ sung bước ổn định ảnh sau OIDN và cập nhật công cụ xuất lại chuỗi khung đã có. Phạm vi từng thay đổi cùng bằng chứng kiểm tra được ghi trong [ghi chú v0.3.1](RELEASE_v0.3.1.md).

Gói thay mã ứng dụng, launcher, helper R2 thuộc ứng dụng, công cụ, test và tài liệu. Runtime native v0.2.0 tiếp tục được dùng. Các thư mục projects, assets và runtime nằm ngoài payload cập nhật; CPU, CUDA/OptiX và LuxCore/OpenCL tiếp tục đi qua các backend đã có.

UPDATE_MANIFEST.json ghi phiên bản, các bản ứng dụng tương thích, pin dependency riêng cho Windows/Linux và SHA-256 của từng file. APPLICATION_RELEASE.json ghi phiên bản ứng dụng cùng commit nguồn. Trình cài kiểm toàn bộ dữ liệu trước khi ghi và sao lưu từng file bị thay.

R2UPSCALE chưa được triển khai trong bản này. Video được xử lý ở kích thước gốc; không tăng độ phân giải hoặc nội suy thêm frame.

## Khôi phục

Dùng lại launcher của gói cập nhật với --rollback; trên PowerShell dùng -Rollback. Receipt và bản sao lưu cho phép khôi phục phiên bản trước. Nếu file đã được chỉnh tiếp sau cập nhật, trình khôi phục báo tên file đó trước khi thay dữ liệu.

## Hồ sơ kiểm tra

APPLICATION_UPDATE_PACKAGE.json ghi kích thước, SHA-256, identity payload và commit của ZIP. APPLICATION_UPDATE_VALIDATION.json ghi các phép kiểm chạy trên đúng gói. Windows dựng helper ứng dụng, cài vào bản sao runtime v0.2.0, chạy bộ kiểm số học, video native, launcher và thoát tiến trình. Linux kiểm chính archive được đưa vào phát hành.

Gói v0.3.1 có tên và identity riêng. ZIP, tag, video và hồ sơ v0.3.0 vẫn giữ identity cũ. Kết quả giảm nhiễu được xác nhận bằng video và phép đo riêng, không suy ra từ việc tạo ZIP hoặc cài thành công.
