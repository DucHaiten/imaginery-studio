# Cập nhật ứng dụng Imaginery Studio v0.3.0

Gói Imaginery_Studio_Application_Update_v0.3.0.zip cập nhật phần ứng dụng trên bộ Studio 0.2.0 đã có. Cùng một ZIP dùng cho Windows x64 và Linux x86-64. Bộ Python, thư viện native, LLVM, DLL, plugin CPU/CUDA và driver tiếp tục dùng từ bản 0.2.0. Không cần tải lại archive Windows đầy đủ.

## Cài trên Windows

Đóng Studio. Giải nén ZIP cập nhật vào một thư mục riêng rồi mở Install-Application-Update.cmd. Nhập đường dẫn thư mục Studio hiện tại, nơi có run-studio.cmd. Trình cài dùng Python đi kèm Studio.

Có thể chạy từ terminal: Install-Application-Update.cmd "D:\Imaginery-Studio". Thay đường dẫn bằng bản cài của bạn. Thêm --check-only để chỉ đối chiếu điều kiện và checksum mà chưa thay file. Sau khi cài thành công, mở run-studio.cmd của bản cài hiện tại.

PowerShell có launcher Install-Application-Update.ps1 với tham số -Studio, -CheckOnly và -Rollback. File CMD không yêu cầu đổi execution policy của PowerShell.

## Cài trên Linux

Bản Linux cần đã được cập nhật lên 0.2.0 bằng gói Linux GPU Update. Đóng Studio, giải nén ZIP ứng dụng vào một thư mục riêng, rồi chạy sh install-application-update.sh "/đường/dẫn/Imaginery-Studio".

Thêm --check-only để chỉ đối chiếu dữ liệu. Sau khi cài xong, mở run-studio.sh như trước. Gói dùng Python 3.12 và các dependency native của bản portable đang có.

## Dữ liệu được giữ

Payload chứa mã ứng dụng, helper R2 cục bộ, launcher, công cụ, test và tài liệu. Thư mục projects, assets và runtime không được thay thế. Backend chọn CPU, NVIDIA CUDA/OptiX và LuxCore/OpenCL của bản 0.2.0 được giữ trong ứng dụng; khả năng sử dụng từng thiết bị vẫn phụ thuộc kết quả dò runtime và driver trên máy.

Đường video R2 mặc định tích lũy radiance thô bằng đối chiếu hình học rồi dùng OIDN một lần để xử lý nhiễu không gian. Kết quả đã lọc không được lưu ngược làm lịch sử. Thiết lập spatial_iterations mặc định bằng 0.

Helper R2 có bản Linux .so và Windows .dll trong app/imaginery, cùng mã C++ và build receipt. Helper tăng tốc bộ lọc à-trous CPU tùy chọn trong ứng dụng; nó không thay renderer, OIDN hoặc driver. Khi helper không tương thích, cùng phép tính có đường NumPy dự phòng. Kết quả đối chiếu được ghi trong bộ kiểm temporal.

UPDATE_MANIFEST.json ghi kích thước, mode và SHA256 của mọi file được cài. Trình cài kiểm toàn bộ payload cùng pin dependency riêng của runtime Windows hoặc Linux đã phát hành trước khi ghi, đối chiếu plugin native đang có, rồi sao lưu từng file bị thay. APPLICATION_RELEASE.json ghi phiên bản ứng dụng 0.3.0 và nguồn cập nhật. runtime/WINDOWS_BUILD.json hoặc manifest Linux vẫn là hồ sơ đúng của runtime 0.2.0 được tái sử dụng.

## Khôi phục bản trước

Trong thư mục gói cập nhật đã giải nén, dùng lại lệnh cài với --rollback. Trên PowerShell dùng -Rollback. Bản sao lưu và receipt nằm trong .imaginery-app-updates của Studio. Nếu một file đã được sửa tiếp sau cập nhật, trình khôi phục báo tên file và dừng trước khi thay dữ liệu đó.

Nếu quá trình cài bị gián đoạn, receipt giữ danh sách file đã xử lý. Lệnh --rollback khôi phục giao dịch đó. Các file dự án, asset và runtime không thuộc giao dịch này.

## Bằng chứng phát hành

APPLICATION_UPDATE_PACKAGE.json ghi identity của ZIP và payload. APPLICATION_UPDATE_VALIDATION.json ghi lượt kiểm trên runtime Windows cũ với mã ứng dụng mới. Tải ZIP và SHA-256 tại [Releases → v0.3.0](https://github.com/DucHaiten/imaginery-studio/releases/tag/v0.3.0). Xem [kết quả xác minh cài đặt Linux](../evidence/r2/linux-shared-package-validation.json) và [báo cáo Windows](../evidence/r2/windows-full-source-validation.json). Video bồ nông R2 nằm trên trang phát hành. Việc tạo ZIP không tự ghi một phép kiểm hoặc mức chất lượng hình ảnh là đạt.
