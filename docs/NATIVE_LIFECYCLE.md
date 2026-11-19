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
