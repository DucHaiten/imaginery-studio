# Đóng phiên native của Studio

Studio giữ scene native trong cache để dùng lại giữa các lệnh render. Khi một phiên ứng dụng kết thúc, tiến trình cần đồng bộ công việc đang hoàn tất và giải phóng các tham chiếu scene trước khi Python bắt đầu hủy module.

## Các đường chạy có sẵn

CLI, MCP qua CLI, render worker, query worker, recipe worker, giao diện Qt và launcher gọi cleanup trong finally của entrypoint. Render worker giữ cache xuyên suốt vòng nhận yêu cầu và đóng phiên khi nhận EOF ở stdin. Giao diện Qt đóng job và worker cả khi thoát qua cửa sổ lẫn QApplication.exit().

Worker đang idle được đóng bằng EOF và được chờ tối đa 10 giây. Nếu quá hạn, tiến trình được dừng và caller nhận lỗi đóng phiên. Exit code khác 0 khi đóng worker cũng được đưa lên caller. Hủy một job đang chạy tiếp tục dùng đường cancellation của ứng dụng.

## Nhúng renderer trong một chương trình Python khác

Chương trình sở hữu phiên gọi imaginery.renderer.release_native_resources() trong finally sau công việc cuối. Nếu chương trình tạo RenderManager hoặc StudioService thì đóng manager trước khi giải phóng tài nguyên renderer. Hàm cleanup đồng bộ native, xóa cache scene do ứng dụng giữ và trả phần bộ nhớ không còn dùng. Hàm có thể gọi nhiều lần; các lệnh render tiếp theo dựng lại cache khi cần.

Atexit là lớp dự phòng. Cleanup chính của sản phẩm diễn ra trong finally, khi các module và backend vẫn còn sống. Hàm không tự unload DLL, thư viện CUDA hoặc thư viện của renderer.

## Hồ sơ kiểm chứng

Chẩn đoán Windows ghi nhận mọi assertion có thể đạt nhưng tiến trình vẫn lỗi trong giai đoạn kết thúc. Vì vậy gate phát hành kiểm cả exit code và thứ tự sự kiện cleanup của từng PID, gồm worker do CLI hoặc GUI tạo ra.

[Đối chiếu lifecycle Windows](../evidence/r2/windows-native-lifecycle-diagnostic.json) lưu lần kiểm đối chứng, không phải kết luận phát hành. Báo cáo APPLICATION_UPDATE_VALIDATION.json của ứng viên phát hành ghi kết quả cuối trên runtime Windows được tái sử dụng. [Kiểm entrypoint Linux](../evidence/r2/linux-entrypoint-exit.json) ghi lần chạy CLI, worker nhận hai yêu cầu và Qt thoát bằng QApplication.exit().

[Lần kiểm Windows số 7](../evidence/r2/windows-native-exit-run7.json) vẫn thất bại: 3 trong 5 tiến trình kết hợp trả mã 0xC0000005 dù explicit cleanup và atexit đều đã hoàn thành. Một lượt cũng phát hiện chuỗi pixel khi resume khác lượt liên tục. Vị trí native gây lỗi và độ chênh pixel chưa được thu ở lần đó. Các entrypoint CLI, worker và Qt riêng của cùng ứng viên thoát 0. Những kết quả này chưa xác nhận điều kiện phát hành.

CI lưu toàn bộ đầu ra còn sống của phép so sánh video khi assertion thất bại. Nếu gate gặp native crash, công cụ chẩn đoán Windows chạy thêm 3 tiến trình cố định, ghi module, offset, context và stack tại exception. Công cụ là debugger riêng, dùng runtime đã phát hành, giữ exit code thực của child và không đổi kết quả gate trước đó. Nó chuyển exception về Windows theo quy tắc [Debugger Exception Handling](https://learn.microsoft.com/en-us/windows/win32/debug/debugger-exception-handling), đọc stack bằng [StackWalk64](https://learn.microsoft.com/en-us/windows/win32/api/dbghelp/nf-dbghelp-stackwalk64), không chỉnh context hoặc bộ nhớ của ứng dụng.

Lần quan sát đầu chưa bắt được exception vì cả 3 child dưới debugger thoát 0. Các lượt quan sát tiếp yêu cầu heap thường bằng _NO_DEBUG_HEAP=1, theo [HeapSetInformation](https://learn.microsoft.com/en-us/windows/win32/api/heapapi/nf-heapapi-heapsetinformation), chỉ trong child chẩn đoán. CI cũng đọc Application Error và Windows Error Reporting event của Python trong khoảng thời gian kiểm tra để lấy fault module từ tiến trình chạy bình thường. Các tiến trình gate gốc giữ nguyên môi trường và mọi lỗi đã ghi nhận.

[Lần kiểm Windows số 8](../evidence/r2/windows-native-exit-run8.json) giữ được đầu ra của hai lần so sánh video thất bại. PNG ở mỗi frame bị ảnh hưởng khác tối đa 1 mức trên thang 255 tại 1 hoặc 2 pixel. Raw radiance khác tối đa 0,119 micro đơn vị tuyến tính; đầu ra reconstructed khác tối đa 2,027 micro. Có sai khác tại frame 0 và 2, trước mốc tiếp tục frame 3. Dữ liệu này chưa chỉ ra một lỗi riêng của checkpoint; phép so sánh chính xác vẫn giữ nguyên để phân biệt nguyên nhân.
