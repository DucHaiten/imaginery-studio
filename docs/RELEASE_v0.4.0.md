# Imaginery Studio v0.4.0: quy trình và dữ liệu đầu vào

Baseline của đợt sửa là commit a061dc40401ae7821f1b6d064e914cd522fc291b, ứng dụng 0.3.0. Bản này triển khai một phần có thể chạy và kiểm được của thiết kế nâng cấp toàn Studio. Các đơn vị còn lại trong thiết kế 841 bước giữ trạng thái chưa triển khai, không được đánh dấu hoàn thành bằng việc tăng phiên bản.

## Thay đổi ở đường chạy thông thường

ProjectStore giữ goal, criteria và active repair trong cùng nguồn project. StudioService dùng các record này trước khi xuất. Các kiểm bắt buộc mặc định là cấu trúc nguồn, dependency và invariant hình học đang có. Goal có thể bổ sung bộ phận cần có, camera cần quan sát hoặc tiêu chí khác. Thiếu evaluator trả UNKNOWN. Tiêu chí bắt buộc UNKNOWN hoặc FAIL giữ kết quả ở candidate.

CPS được nối ở phần hợp đồng công việc và sửa có phạm vi: revision gốc, target, trường được sửa, target được bảo vệ, effect thực tế và acceptance hiện tại. Phần suy luận sáng tạo và lập kế hoạch ngôn ngữ vẫn do host bên ngoài thực hiện. Bản này chưa triển khai toàn bộ CPS kernel, Factory body generation hoặc CCA.

NCL có accepted delta cho authored canon và subjective state, idempotent event ID, kiểm version, hash chain, nhánh độc lập và replay tất định không gọi model. Adapter này không tự xác nhận kết quả vật lý của thế giới; loại sự kiện đó cần EngineHost adapter chưa nằm trong bản cập nhật.

## Tài sản, vật liệu và animation

- Cache import kiểm source, override và các file phát sinh bằng hash. Builder đi qua importer và dùng chung đăng ký clip với source.merge.
- Renderer, exporter và collider dùng chung cách chọn geometry parts. Primitive mesh export dùng cùng quy ước kích thước, UV và tessellation với đường mesh của renderer.
- OBJ nhận đơn vị khai báo và lưu rõ trường hợp đang giả định đơn vị. UV thiếu hoặc không hợp lệ được chẩn đoán theo primitive, material và UV set.
- Export áp texture factor theo không gian màu được khai báo. Các trường hợp channel dùng mapping không tương đương, filter/clamp không thể giữ đúng hoặc material chưa có adapter được ghi loss; chế độ require_material_fidelity từ chối material loss trước khi công bố.
- Các instance nhập riêng giữ placement, skin và clip riêng. Skin/morph không bị xóa chỉ vì file không có animation clip.
- Native position/scale tracks LINEAR và STEP có glTF channels thật. Euler rotation và tổ hợp imported clip đã retime với native tracks chưa có composed-animation adapter. API trả lỗi preflight cho các trường hợp đó; static_snapshot là lựa chọn lấy pose tại thời điểm khai báo.

## Hình học và bề mặt

Kiểm mesh tập trung ở validator dùng chung: dạng array, số hữu hạn, index nguyên và hợp lệ, UV/normals đúng số lượng, tam giác suy biến và các yêu cầu topology đã khai báo. Hình học dạng tấm được giữ hợp lệ khi tác vụ không yêu cầu khối kín. Khi yêu cầu kín, edge và vertex-fan không manifold làm kết quả fail.

Field cache gắn với byte nguồn và identity triển khai, kiểm cả output đã cache. Field binding được hỗ trợ dùng cùng nguồn tham số cho hình học và bề mặt. Worker hình học thật và dependency của nó tham gia compiler identity; output binary và PLY được kiểm sau triangulation.

Các yêu cầu contact đo khoảng cách bằng FCL trên collider được hỗ trợ. Coverage thiếu cho curve hoặc biểu diễn chưa có adapter được báo rõ. Đây chưa phải rigid-body solver hoặc chứng minh self-intersection toàn diện.

## Công việc nền và video

Job có owner PID cùng identity thời điểm tạo tiến trình, project slot qua khóa hệ điều hành, dữ liệu đầu vào được giữ và trạng thái được đọc lại qua nhiều tiến trình. CLI không ghi các giá trị mặc định của parser đè lên preset nếu người dùng không truyền chúng.

Video dùng cùng đường job ở UI, CLI và MCP. Resume kiểm checkpoint và dữ liệu đầu vào. File encode được tạo riêng, kiểm metadata và giải mã thực trước khi chuyển thành output. Cancellation được theo dõi cả trong giai đoạn encode và decode. Job hoàn tất render và goal được chấp nhận là hai trạng thái riêng.

## Những phần còn chưa triển khai

- Tái tạo hình học đa ảnh có hiệu chuẩn, fit likeness và estimator độ sâu được nối bắt buộc theo goal.
- Đánh giá chất lượng thị giác liên tục trên toàn bề mặt, ngoài coverage camera và các invariant đo được.
- Executor hội tụ radiance thô theo sai số và ngân sách.
- Session recording đầy đủ gắn vòng đời tác vụ.
- Toàn bộ registry/applicability, bộ lập kế hoạch tự sinh thân công cụ, EngineHost và hợp nhất NCL/CCA theo thiết kế đầy đủ.
- Các adapter còn thiếu đã được nêu cụ thể trong loss report hoặc unsupported diagnostic.

Không có số đo tăng tốc tổng thể hoặc kết luận chất lượng tái tạo chân dung chỉ từ các regression kỹ thuật. Các sửa này xử lý các nguyên nhân mất dữ liệu, bỏ bước và nhận nhầm trạng thái đã được tái hiện; chất lượng hình ảnh cuối vẫn cần evaluator phù hợp mục tiêu.

## Quyền sở hữu native trên Windows

Nhóm kiểm mở rộng đã làm lộ lỗi AV khi đóng tiến trình có biên dịch LLVM mới, dù các assertion Python đều đạt. Đối chiếu đúng DLL đã phát hành xác định đường lỗi qua destructor của LLVM global context. Bản sửa core chuyển sang context do Dr.Jit tạo và hủy, dùng cùng context trong cả ORCv2 và MCJIT, rồi giải phóng trước khi đóng API LLVM. Lỗi này được kiểm riêng với cache trống và cache đã có.

Core mới được đặt trong thư mục ứng dụng và nạp trước native renderer. Baseline runtime trên đĩa được giữ nguyên; đây vẫn là một thay đổi ở implementation native đang chạy. Biên bản build giữ commit nguồn, patch, hash DLL, danh sách export và giấy phép. Cache kernel, fingerprint triển khai và frame receipt ghi nhận implementation này. Đường gọi CUDA tường minh dùng cùng core đã chọn; bản cập nhật chưa có bằng chứng render lại trên phần cứng GPU.

## Bằng chứng

Các test mới nằm trong tests/test_*_upgrade.py. Hồ sơ evidence/workflow_v040 liên kết 48 mục audit với phạm vi xử lý và kiểm chạy thực tế. Bộ hiện tại dùng file GLB, OBJ, PLY, texture, native frame và MP4 được tạo trong lúc kiểm; các trường hợp không có dữ liệu hoặc runtime được ghi skipped cùng lý do.

Native Linux và native Windows là hai phạm vi riêng. Tình trạng Windows/GPU phải đọc từ receipt đúng commit; mã lựa chọn thiết bị hoặc việc đóng gói chung không thay bằng chứng chạy trên thiết bị.
