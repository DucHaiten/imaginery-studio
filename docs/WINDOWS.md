# Imaginery Studio trên Windows x64

Bản Windows sử dụng giao diện Qt native, cùng nguồn cảnh, Ink geometry compiler, vật liệu và renderer của ứng dụng. Bộ chạy chứa Python, Node, LLVM, FFmpeg và các thư viện native. Máy dùng bản ZIP không phải cài Python hoặc Visual Studio.

## Mở ứng dụng

- Giải nén toàn bộ thư mục Imaginery-Studio vào một đường dẫn có quyền ghi.
- Nếu bản đầy đủ được chia thành .zip.part001, .zip.part002 và các phần tiếp theo, tải đủ các phần cùng file .zip.sha256, Restore-Windows.ps1 và Restore-Windows.cmd vào một thư mục. Nhấp đúp Restore-Windows.cmd để ghép, đối chiếu SHA256 và giải nén. Mỗi phần tối đa 1.5 GB; nội dung sau khi ghép giữ đầy đủ các cảnh và tài nguyên. Trình khôi phục dừng nếu thư mục Imaginery-Studio đã tồn tại, để giữ các dự án đang có.
- Chạy run-studio.cmd. Có thể dùng run-studio.ps1 trong PowerShell.
- Cảnh 00_welcome là cảnh 3D tự chứa để kiểm tra giao diện và render. Bản đóng gói đầy đủ còn có bảy cảnh thử nghiệm cùng mesh và texture gốc.
- Dùng nút Open để mở project.json của cảnh khác. Đường dẫn có dấu cách và tên Unicode được truyền dưới dạng đối số riêng.
- start-agent-mcp.cmd mở giao tiếp MCP stdio cho agent. Có thể truyền đường dẫn thư mục dự án làm đối số đầu tiên.

## CPU và GPU

Ứng dụng chọn thiết bị từ các backend có thực trên máy. CPU dùng Mitsuba LLVM/Embree. NVIDIA dùng CUDA/OptiX khi thiết bị và driver tương thích được phát hiện. Backend LuxCore cung cấp đường OpenCL cho GPU có driver OpenCL phù hợp, gồm các thiết bị AMD, Intel và NVIDIA mà driver báo khả dụng.

Danh sách thiết bị trong ứng dụng là kết quả dò runtime, không suy từ tên hãng. Bản ZIP không chứa driver GPU. Không có GPU thì có thể chọn CPU. Một model GPU chưa được chạy thử không được đánh dấu đã kiểm chứng chỉ vì cùng hãng với model khác.

Native B-spline plugin được biên dịch riêng thành DLL Windows, đăng ký llvm_ad_rgb và cuda_ad_rgb. Bản vá endpoint giữ nguyên control point và hình học. File runtime/native/CURVE_PLUGIN.json lưu hash DLL, phiên bản ABI, nguồn và các variant được biên dịch.

Bộ chạy Windows dùng LLVM 22.1.0 cùng bản sửa Dr.Jit cho việc đăng ký symbol COFF của JIT. Bản sửa giữ các callback cấp phát bộ nhớ, mã kernel và danh sách export của Dr.Jit 1.5.0; LLVM này đồng thời có bản sửa upstream cho việc giải phóng bộ nhớ theo luồng khi đóng DLL. Nguồn, patch, giấy phép và hash từng DLL được giữ trong runtime/sources/drjit-windows và runtime/native/DRJIT_WINDOWS.json.

## Bằng chứng cho từng gói

runtime/WINDOWS_BUILD.json ghi phiên bản các thành phần, hash đầu vào và commit nguồn. evidence/windows/report.json ghi hệ điều hành đã chạy kiểm tra và từng kết quả thực tế: transaction đa tiến trình, Ink geometry, FCL, OIDN, endpoint B-spline, giao diện Qt, render PNG/EXR, recipe worker, hủy tiến trình và encode/decode MP4.

Workflow Windows chạy trên Windows Server 2022 x64. Mục tiêu phân phối là Windows 10/11 x64. Thành công trên runner xác nhận chính bản Windows đã được nạp và chạy tại hệ điều hành được ghi trong báo cáo; báo cáo không tự đánh dấu GPU hoặc một phiên bản Windows khác đã được thử. Mức CPU của plugin là AVX2/FMA3, theo ABI của renderer được pin.

## Tự biên dịch từ mã nguồn

Build host cần Python 3.12 x64, Visual Studio 2022 Build Tools với thành phần Desktop development with C++, và CMake. Chạy setup-windows.ps1. Script tạo build/windows/Imaginery-Studio, tải các bản phân phối và SDK có hash được pin, biên dịch các DLL rồi chạy bộ kiểm tra native với cache JIT riêng, mới cho từng phần. Dùng tham số -InPlace nếu muốn lắp bộ chạy trực tiếp vào source checkout. Tham số -ContentZip nhận gói nội dung dùng chung và giữ nguyên mesh/texture của các cảnh.

Workflow Windows x64 portable studio giữ đường build runtime đầy đủ và được chạy thủ công. Từ bản ứng dụng 0.3.0, workflow Application update on preserved Windows runtime dùng lại bộ native 0.2.0 đã phát hành, cài payload ứng dụng mới rồi chạy các phép kiểm numerical và guide/video trên Windows. File runtime được đối chiếu hash trước và sau lượt kiểm. Gói cập nhật nhỏ có receipt riêng; runtime/WINDOWS_BUILD.json tiếp tục ghi đúng runtime nền đã được biên dịch trước đó. Bản phát hành đã có không bị ghi đè khi chạy lại workflow.

## Ghi chú triển khai

Windows dùng cơ chế DLL search directory, đường dẫn node.exe/ffmpeg.exe và khóa transaction một byte bằng msvcrt. Linux tiếp tục dùng ELF và flock. Cửa sổ Windows không bị chuyển sang offscreen do thiếu biến DISPLAY. Chỉ bộ kiểm tra tự động hoặc tham số --offscreen chọn chế độ đó. Recipe bị hủy kéo theo các tiến trình con bằng cơ chế process tree của hệ điều hành.
