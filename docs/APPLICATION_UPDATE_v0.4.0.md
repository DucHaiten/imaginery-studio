# Cập nhật ứng dụng Imaginery Studio v0.4.0

Đây là đợt triển khai đầu tiên từ bản thiết kế nâng cấp toàn Studio đã đối chiếu v1.5, CPS, NCL và 48 mục audit. Mã ứng dụng chuyển từ 0.3.0 sang 0.4.0. Phần triển khai nằm trực tiếp trong ProjectStore, StudioService, compiler, importer, exporter và job worker.

Gói Imaginery_Studio_Application_Update_v0.4.0.zip cập nhật ứng dụng trên bản cài 0.2.0 hoặc 0.3.0 dùng runtime nền 0.2.0. Nó cũng nhận bản ứng dụng 0.4.0 khi cần áp lại đúng payload. Runtime, dự án và thư viện asset của bản cài không nằm trong payload. Điều kiện tương thích được đối chiếu bằng manifest và checksum trước khi thay file.

Trên Windows, ứng dụng có hai DLL Dr.Jit và nanothread đặt riêng trong app/imaginery/_native/windows. Core Dr.Jit được biên dịch từ đúng commit nền với bản sửa quyền sở hữu context LLVM, giữ nguyên export ABI. Loader kiểm hash LLVM, hash core nền và bản sửa, rồi nạp đúng hai DLL này trước renderer. DLL trong runtime nền vẫn giữ nguyên trên đĩa. APPLICATION_RELEASE.json ghi riêng application_native_core và baseline_runtime_rebuilt; runtime_rebuilt có giá trị true khi gói có core ứng dụng được biên dịch lại.

## Cài đặt

Trên Windows, đóng Studio, giải nén gói vào một thư mục riêng và mở Install-Application-Update.cmd. Nhập thư mục bản cài hiện tại có run-studio.cmd. Launcher dùng Python đã đi kèm bản cài. Tham số --check-only chỉ kiểm điều kiện và payload.

Trên Linux, bản cài cần runtime nền 0.2.0 đã được cập nhật trước đó. Chạy install-application-update.sh với đường dẫn thư mục Studio. Launcher chọn Python 3.12 của chính bản cài.

Sau khi cài, APPLICATION_RELEASE.json ghi application_version 0.4.0 và commit nguồn. Manifest runtime cũ tiếp tục ghi identity của thư viện native. Mở Studio bằng launcher đang có.

## Khôi phục

Chạy lại launcher của gói với --rollback. Receipt lưu từng file đã thay cùng bản sao trước cập nhật. Nếu một file đã được sửa tiếp sau lần cài, trình khôi phục báo file đó trước khi ghi đè. Dữ liệu project, asset và runtime không thuộc giao dịch khôi phục ứng dụng.

## Hành vi mới

- Khi xuất GLB hoặc ZIP dự án qua giao diện, CLI hay MCP, service chạy kiểm cấu trúc, dependency và yêu cầu hình học. Mục tiêu đã cấu hình thuộc project và được giữ qua các lần chỉnh sửa.
- Các góc nhìn đã khai báo được render và đối chiếu trạng thái trước khi kết quả được chấp nhận. Đây là bằng chứng đã quan sát đúng camera và dữ liệu, không phải phép đo độ giống khuôn mặt.
- Bản xuất chưa đạt tiêu chí bắt buộc nằm ở đường dẫn candidate. API trả đường dẫn thực cùng acceptance report; file đã chấp nhận trước đó được giữ.
- Job lưu dữ liệu đầu vào và hash nội dung asset. Đổi asset mà không đổi số revision vẫn làm kết quả cũ trở thành stale.
- Render nền có tiến trình sở hữu riêng; một phiên CLI/MCP khác có thể đọc trạng thái và hủy. Video có resume theo checkpoint đúng dữ liệu đầu vào và kiểm giải mã trước khi công bố.
- Import, geometry cache, vật liệu và animation được kiểm theo các trường hợp cụ thể trong bộ regression mới. Trường hợp chưa có adapter trả chẩn đoán theo thuộc tính thay vì mất dữ liệu âm thầm.

## Phạm vi xác minh

Việc đóng ZIP chứng minh CRC, danh sách file và SHA-256 của payload. Nó không tự chứng minh đã cài hoặc chạy trên Windows/GPU. Hồ sơ kiểm chạy được lưu riêng trong evidence/workflow_v040 và artifact của workflow Application update on preserved Windows runtime.

Workflow CI giữ phép kiểm R2 và native shutdown hiện có, đồng thời chạy thêm regression importer, geometry, dependency, recipe, bundle, job, video, workflow và NCL trên bản cài dùng runtime Windows đã phát hành. Chỉ một lượt CI thành công đúng commit mới là bằng chứng cho commit đó.

Nhóm nâng cấp chạy trong năm tiến trình mới theo thứ tự cache trống, cache đã có, cache đã có, cache trống, cache trống. Ba lượt cache trống dùng thư mục độc lập. Mọi lượt phải qua assertion, xác nhận đúng DLL đang nạp, hoàn tất cleanup và thoát 0. Exception native hoặc một lượt thất bại vẫn làm toàn bộ gate thất bại. Xem [chẩn đoán vòng đời native](NATIVE_LIFECYCLE.md).

Xem [phạm vi triển khai](RELEASE_v0.4.0.md), [hợp đồng quy trình](WORKFLOW_v0.4.0.md) và [API agent](AGENT_API.md).
