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

[Lần kiểm Windows số 7](../evidence/r2/windows-native-exit-run7.json) vẫn thất bại: 3 trong 5 tiến trình kết hợp trả mã 0xC0000005 sau explicit cleanup và callback atexit của Imaginery. Marker này chỉ xác nhận callback của ứng dụng, chưa xác nhận các callback đăng ký trước đó của Mitsuba và Dr.Jit đã chạy xong. Một lượt cũng phát hiện chuỗi pixel khi resume khác lượt liên tục. Vị trí native gây lỗi và độ chênh pixel chưa được thu ở lần đó. Các entrypoint CLI, worker và Qt riêng của cùng ứng viên thoát 0. Những kết quả này chưa xác nhận điều kiện phát hành.

CI lưu toàn bộ đầu ra còn sống của phép so sánh video khi assertion thất bại. Nếu gate gặp native crash, công cụ chẩn đoán Windows chạy thêm 3 tiến trình cố định, ghi module, offset, context và stack tại exception. Công cụ là debugger riêng, dùng runtime đã phát hành, giữ exit code thực của child và không đổi kết quả gate trước đó. Nó chuyển exception về Windows theo quy tắc [Debugger Exception Handling](https://learn.microsoft.com/en-us/windows/win32/debug/debugger-exception-handling), đọc stack bằng [StackWalk64](https://learn.microsoft.com/en-us/windows/win32/api/dbghelp/nf-dbghelp-stackwalk64), không chỉnh context hoặc bộ nhớ của ứng dụng.

Lần quan sát đầu chưa bắt được exception vì cả 3 child dưới debugger thoát 0. Các lượt quan sát tiếp yêu cầu heap thường bằng _NO_DEBUG_HEAP=1, theo [HeapSetInformation](https://learn.microsoft.com/en-us/windows/win32/api/heapapi/nf-heapapi-heapsetinformation), chỉ trong child chẩn đoán. CI cũng đọc Application Error và Windows Error Reporting event của Python trong khoảng thời gian kiểm tra để lấy fault module từ tiến trình chạy bình thường. Các tiến trình gate gốc giữ nguyên môi trường và mọi lỗi đã ghi nhận.

Lần kiểm Windows số 9 vẫn có 4 trong 5 tiến trình gate kết thúc bằng 0xC0000005 sau khi đạt cả 32 assertion. Ba tiến trình dưới debugger dùng heap thường đều thoát 0; Application event log không có bản ghi Python phù hợp. Do đó lượt chẩn đoán kế tiếp dùng DLL ghi exception ngay trong tiến trình bình thường sau khi pytest trả kết quả. DLL chỉ ghi địa chỉ, thanh ghi, snapshot module và stack rồi trả EXCEPTION_CONTINUE_SEARCH. Nó không sửa context, không xử lý hoặc che exception và không sửa exit code. DLL chỉ thuộc CI; package ứng dụng không phụ thuộc vào nó. Năm tiến trình gate gốc vẫn chạy trước các lượt chẩn đoán, không nạp DLL này.

Bootstrap CI đăng ký một marker atexit trước mọi native import. Vì callback atexit chạy theo thứ tự ngược lúc đăng ký, marker bootstrap.atexit.last xác nhận các callback Python đăng ký sau nó đã trở về. Sự có mặt hoặc vắng mặt của marker ở một PID bị lỗi phân biệt giai đoạn callback atexit với giai đoạn hủy module hoặc DLL tiếp theo.

[Lần kiểm Windows số 8](../evidence/r2/windows-native-exit-run8.json) giữ được đầu ra của hai lần so sánh video thất bại. PNG ở mỗi frame bị ảnh hưởng khác tối đa 1 mức trên thang 255 tại 1 hoặc 2 pixel. Raw radiance khác tối đa 0,119 micro đơn vị tuyến tính; đầu ra reconstructed khác tối đa 2,027 micro. Có sai khác tại frame 0 và 2, trước mốc tiếp tục frame 3. Dữ liệu này chưa chỉ ra một lỗi riêng của checkpoint.

[Đối chiếu fixture đã giữ](../evidence/r2/native-fixture-equivalence-retained.json) tách hai yêu cầu: test state R2 tiếp tục đòi np.array_equal sau save/load; fixture native 128×80 ghi byte equality thực tế riêng với gate sai số đo được. Raw dùng rtol 1 micro và atol 0,2 micro; reconstructed có chênh tuyệt đối tối đa 3 micro; PNG chênh tối đa 1 mức và không quá 0,1% số pixel. Các hợp đồng sample, source, thời gian, kích thước và dữ liệu hữu hạn vẫn bắt buộc. Cả hai case đạt 258 hợp đồng mỗi case; năm negative control vượt ngưỡng hoặc đổi SPP đều bị từ chối. Việc này không đổi gate native crash và không đổi tiêu chí QA của film.

[Lần kiểm Windows số 10](../evidence/r2/windows-native-exit-run10.json) ghi được exception trong tiến trình bình thường. Lỗi execute 0xC0000005 ở địa chỉ thuộc LLVM-C.dll+0x64f2c0 tại snapshot trước shutdown, sau marker bootstrap.atexit.last. Năm gate gốc vẫn có 3 lần crash và cùng đạt 32 assertion. Lượt chẩn đoán tiếp ghi VirtualQuery ở fault address cùng các word đầu stack để xác định vùng mã còn mapped hay đã bị unload; chưa suy ra lifetime fix chỉ từ snapshot cũ.

Lần kiểm số 11 vẫn có 2 trong 5 gate crash; ba child chẩn đoán dùng cache đã làm nóng đều thoát 0. Vì chẩn đoán cần đi qua biên dịch LLVM, mỗi child chẩn đoán tiếp theo có cache trống riêng. Năm gate gốc vẫn giữ chuỗi cold/warm ban đầu. Không thay runtime, không đổi cleanup và chưa áp pin DLL khi trạng thái vùng nhớ ở thời điểm lỗi chưa được xác nhận.

## Lifetime của LLVM trên Windows

[Lần kiểm số 12](../evidence/r2/windows-native-exit-run12.json) tái hiện lỗi ở cả ba child chẩn đoán có cache trống. Fault address ở LLVM-C.dll+0x64f2c0 có state MEM_FREE, mã 0x10000. Word đầu stack là địa chỉ trở về RtlProcessFlsData+0xf4; tiếp theo có LdrShutdownProcess và RtlExitUserProcess. Callback FLS của Windows gọi vào mã LLVM đã bị gỡ mapping sau khi mọi callback atexit Python hoàn tất. [PE của đúng DLL đã phát hành](../evidence/r2/windows-llvm-pe.json) xác nhận RVA này vốn thuộc section .text có quyền execute, không phải section dữ liệu.

Trong [core Dr.Jit đang dùng](https://github.com/mitsuba-renderer/drjit-core/blob/3b96411288b9938889045308654ba37d4ef24b71/src/llvm_api.cpp), jitc_llvm_api_shutdown gọi FreeLibrary đối với LLVM. Ứng dụng trước đó chỉ giữ handle CRT, chưa sở hữu lifetime của LLVM. Bản sửa trong runtime_paths tải đúng LLVM-C.dll đi kèm, kiểm đường dẫn thực bằng GetModuleFileNameW và samefile, rồi dùng [GetModuleHandleExW với PIN và FROM_ADDRESS](https://learn.microsoft.com/en-us/windows/win32/api/libloaderapi/nf-libloaderapi-getmodulehandleexw) trên mapping đó. Module còn tồn tại đến khi Windows kết thúc tiến trình và các native exit callback; cleanup tài nguyên và normal exit tiếp tục chạy. Không dùng os._exit, không đổi exception hoặc exit code, không thay DLL đã phát hành. Linux giữ đường chạy hiện có.

Việc tải hoặc pin thất bại phát lỗi ngay; configure_runtime chỉ ghi trạng thái thành công sau khi hoàn tất. Candidate này phải qua lại đủ năm tiến trình combined bình thường, native video và CLI/worker/Qt. Kết quả của child có tracer không thay thế gate đó.

[Nghiệm thu lifetime trên Windows](../evidence/r2/windows-llvm-lifetime-fix-validation.json) của commit c7bcd35184d1e142c9e9f8a6ac45bc3739fc679b đã đạt: cả năm tiến trình combined, mỗi tiến trình 32 test, thoát 0 với đủ marker lifecycle. Native video, CLI, worker nhận EOF và Qt main đều đạt và thoát 0. Runtime trước và sau kiểm tra giữ nguyên SHA của từng file. Lượt đạt này không chạy child có tracer. Source candidate tích hợp adapter directional và bốn test parity tiếp tục có receipt riêng; các lần thất bại trước đó giữ nguyên trạng thái.

## Context LLVM trong bản nâng cấp 0.4.0

[Lượt CI thứ hai của nhóm nâng cấp](../evidence/workflow_v040/windows_shutdown_second_ci.json) đạt 174 assertion và bỏ qua 2 case ở cả ba tiến trình. Tiến trình cache trống vẫn lỗi đọc 0x1888 tại LLVM-C.dll+0x64f8df sau bootstrap.atexit.last; hai tiến trình tiếp dùng cache đã có thoát 0. Vùng mã còn MEM_COMMIT và PAGE_EXECUTE_READ, nên đây không phải lỗi module bị gỡ mapping đã sửa bằng PIN.

[Đối chiếu binary và nguồn](../evidence/workflow_v040/windows_context_lifetime_diagnosis.json) dùng DLL có SHA khớp CI. Fault nằm trong vòng duyệt heap của rpmalloc và stack đi qua LLVMContext destructor. LLVMGetGlobalContext đăng ký destructor cho một static C++ thông thường, không thuộc ManagedStatic được LLVMShutdown giải phóng. Vì vậy ứng dụng không thêm một hook LLVMShutdown thiếu điều kiện sở hữu.

tools/build_drjit_windows.py vá đúng nguồn Dr.Jit đã pin: thêm LLVMContextCreate và LLVMContextDispose, tạo module MCJIT bằng LLVMModuleCreateWithNameInContext, hủy các engine trước context và hủy context trước FreeLibrary. Cleanup cũng xử lý context trong lần khởi tạo dở dang. API export của DLL phải giữ nguyên; LLVM-C.dll vẫn là bản đã phát hành.

Đường cập nhật ứng dụng xây core trong app/imaginery/_native/windows, kiểm cả hash baseline và DLL mới, rồi preload nanothread và Dr.Jit trước import renderer. Nếu một core khác đã được nạp, cấu hình báo lỗi trước khi tạo thêm core thứ hai. Cache kernel có namespace theo manifest core mới; lời gọi CUDA trực tiếp dùng cùng đường DLL. Hash byte implementation và frame receipt cũng chứa identity native.

Gate mới giữ năm tiến trình R2 và bổ sung năm tiến trình nhóm nâng cấp, trong đó ba lượt có cache trống riêng. Tracer chỉ ghi nhận exception rồi chuyển nguyên về Windows. Mỗi lượt phải xác minh đúng một mapping cho từng DLL ứng dụng, đúng identity trước và sau pytest, hoàn tất lifecycle và thoát 0. Build receipt hoặc syntax check không thay thế lượt CI đạt trên Windows.
