# Hiệu năng xử lý actor, v0.5.1

Phạm vi phát hành: v0.5.1-progress.9, kế tiếp commit progress.8 77c8fcfc4f344e802df4f32b3966392534937b55. Quyết định nghiệm thu giới hạn ở phép đối chiếu và số đo được dẫn dưới đây; mục tiêu sản phẩm tổng thể tiếp tục được giữ trong execution_index.json.

## Kết quả đo

Thời gian trung bình để xử lý frame nhân vật giảm từ 48,822 giây ở bản được lưu giữ xuống 32,568 giây ở bản kết hợp hai thay đổi. Mức giảm là 16,254 giây, tương đương 33,292%. Phép đo dùng bốn tiến trình mới theo thứ tự bản gốc, bản tối ưu, bản tối ưu, bản gốc; mỗi bản được đo hai lần. [Báo cáo so sánh](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

Thời gian trung bình của từng giai đoạn:

- Tạo bản lưu nguồn và các tệp phụ thuộc: từ 7,445 xuống 3,286 giây.
- Chuẩn bị snapshot: từ 27,193 xuống 18,383 giây.
- Lưu các tệp phụ thuộc của scene đã biên dịch: từ 7,656 xuống 4,094 giây.
- Giai đoạn renderer native: từ 6,464 lên 6,748 giây, tăng 0,285 giây.

Phần thời gian giảm nằm ở khâu lưu dữ liệu và chuẩn bị snapshot. Giai đoạn renderer native không nhanh hơn trong phép đo này. Thời gian hàng đợi, service và giao diện không nằm trong phạm vi đo. [Số đo theo giai đoạn](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

## Thay đổi trong xử lý

Bước ghép chuyển động khuôn mặt truyền kết quả kiểm tra đã hoàn tất cho bước hiệu chỉnh normal. Kết quả đi kèm một admission nội bộ, chỉ được dùng một lần trong chính lượt compose đồng bộ đó. Cơ chế áp dụng chung cho actor đáp ứng hợp đồng hiện hành. Admission đối chiếu actor, binding, các mảng và thư mục dự án, kiểm tra hash nội dung hiện tại rồi kiểm tra lại hash của file deformation. Khi đọc normal correction độc lập, toàn bộ kiểm tra facial và vùng sở hữu vẫn chạy; consumer surface vẫn thực hiện kiểm tra riêng. So sánh trên fixture ghi nhận số lần đọc face giảm từ hai xuống một cho mỗi compose, từ bốn xuống hai cho mỗi prepare; dữ liệu rest, posed, body và PLY đã chuẩn bị giữ nguyên byte tại bảy thời điểm được lấy mẫu. [Bằng chứng admission](../../evidence/actor_pipeline_performance_v051/normal-admission/comparison.json)

Bộ đọc dependency Wavefront tách token trực tiếp đối với các dòng ASCII đơn giản. Dòng có dấu nháy, escape, comment, ký tự ngoài ASCII hoặc khoảng trắng đặc biệt tiếp tục đi qua shlex, giữ nguyên cách báo lỗi cú pháp. Kiểm tra capture riêng đối chiếu đúng kết quả token của toàn bộ 131.220 dòng OBJ/MTL thực tế, gồm 64 dòng đi qua fallback; cả 72 file được lưu cùng tên file đều giữ nguyên. [Kiểm tra tokenizer](../../evidence/actor_pipeline_performance_v051/wavefront/result.json)

## Dữ liệu được giữ nguyên và phạm vi kết quả

Cả bốn lượt đo nhân vật dùng cùng định danh nguồn, binding và payload hiệu chỉnh normal, pose tại 0,516180 giây, camera oblique, ảnh 480 × 480, 24 spp, hai luồng CPU, seed 183 và tắt denoise. Cả 17 file PLY đã chuẩn bị cùng các mảng được đọc ra đều khớp byte. Các thuộc tính shader của 11 material khớp sau khi chuẩn hóa đường dẫn di chuyển và tên sinh từ định danh nguồn/domain đã kiểm chứng; cả 11 tham chiếu texture giữ nguyên dữ liệu. PNG và EXR thô khớp từng byte. Đường dẫn provenance cùng định danh của implementation/cache có thể khác giữa các lượt đo. [Xác minh](../../evidence/actor_pipeline_performance_v051/actual/verification.json), [so sánh](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

Định danh ứng dụng gốc là faf14ff214216f6256beb40745c539924d7127c2a6e028644bc7297116617483. Định danh bản kết hợp tối ưu là 5c882d14cbc204ea1fe8e6954cec03fe38e72d821be9259e70c5de59b000744a. Cả hai giữ nguyên trong suốt các lượt đo tương ứng. [Định danh implementation](../../evidence/actor_pipeline_performance_v051/actual/comparison.json)

Kết quả giới hạn ở frame này trên một máy. Cache hệ điều hành không được xóa giữa các lượt. Survey numeric trên bản đã đóng băng vẫn chạy đồng thời; lúc bắt đầu còn có một tác vụ ngắn chỉ đọc để ước lượng dung lượng lưu giữ. Các lỗi đường dẫn ở bước kiểm kê sau đo được sửa bằng cách đọc lại output sẵn có, không chạy lại giai đoạn ứng dụng đã tính thời gian. Các số đo này chưa xác lập tốc độ xử lý cả video hoặc chất lượng hình ảnh cuối. [Điều kiện đo](../../evidence/actor_pipeline_performance_v051/actual/comparison.json), [khôi phục bước quan sát](../../evidence/actor_pipeline_performance_v051/actual/observer-failures.json)
