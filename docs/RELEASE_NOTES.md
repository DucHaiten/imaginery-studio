# Imaginery Studio VM 0.1.0

Ngày ghi nhận: 19/11/2026. Nền tảng đã kiểm tra: Linux x86_64 trên máy ảo của assistant, render bằng CPU. Ứng dụng dùng Qt, Mitsuba 3.9.1 với LLVM/Embree và công cụ hình học Ink đã pin nguồn. Không yêu cầu RTX4090.

## Chức năng đã xác minh

- Giao diện Qt thực hiện chọn đối tượng, sửa inspector/vật liệu/camera, undo/redo, lưu/mở lại, timeline, recipe Python, render và xuất file. QTest đã chạy các thao tác bằng sự kiện chuột và bàn phím; video cửa sổ thật gồm 466 frame ở 8 fps, dài 58,25 giây. Từng frame MP4 đã được giải mã và đối chiếu RGB với PNG đầu vào. Đó là kiểm tra chức năng trên cảnh thử nhỏ, với hash mã tại thời điểm quay được ghi trong báo cáo.
- Inspector, recipe, CLI và MCP cùng đi qua nguồn project.json có revision. Hình học, vật liệu, đèn và camera giữ ID. Ảnh render giữ snapshot cùng camera của lượt tạo ảnh; picking trên ảnh cũ dùng đúng snapshot đó. Mở dự án khác tách queue và kết quả pick của dự án trước.
- Ink tạo mesh trước bước pixel hóa. Trong phép thử sau khi chuyển thư mục ứng dụng, sửa cửa mở từ 1 m thành 1,2 m đã biên dịch lại hình học và đổi hash mesh. Scene vẫn là nguồn 3D chỉnh sửa được.
- Agent bên ngoài kết nối qua MCP stdio hoặc CLI để đọc nguồn, sửa cảnh, render, nhận ảnh/ROI và ray-pick đối tượng. Phép thử MCP đã trả image block của PNG thật. Studio không kèm một model ngôn ngữ riêng và chưa chứng minh mức tăng năng lực của model bằng đối chứng.
- Renderer CPU xuất PNG, EXR tuyến tính và AOV. OIDN khử nhiễu trên CPU, giữ radiance gốc riêng. Portrait đã render native 3840 × 2160 ở 256 spp, seed 174031, revision 17, bằng 8 luồng: 1.062,950 giây native render; 1.086,267 giây toàn lượt; peak RSS 2,133 GB. Bản 64 spp trước đó cùng provenance được giữ riêng. Crop mặt và vải của mỗi lượt có tên và hash riêng, lấy trực tiếp từ PNG gốc.
- Sáu preset tạo mới được: hành lang, phòng ban ngày, motel ban đêm, rừng, bờ biển, chân dung/vật liệu. Cả sáu có frame native hoàn thành. Gallery ghi riêng revision nguồn và revision ảnh; việc có một frame không thay cho nghiệm thu mọi góc máy của cảnh.
- Runtime đã chạy trong thư mục khác có dấu cách, không dùng PYTHONPATH phát triển. Báo cáo portable ghi 21 lệnh kiểm tra hoàn thành, gồm CLI/MCP, biên dịch Ink, render CPU, nhập OBJ, xuất GLB/ZIP, va chạm FCL và MP4 hai frame. Hai frame MP4 được giải mã và đối chiếu RGB với PNG native. Thử nghiệm motion blur đã tích lũy các thời điểm khác nhau trong EXR tuyến tính và mã hóa video thật.

## Sửa đóng gói nguồn dự án

Export Project ZIP và gói ứng dụng đọc tiếp import record để giữ canonical glTF/OBJ, buffer, ảnh, giấy phép và source animation. Field manifest giữ thêm mask và height map được tham chiếu. Regression đã xuất ZIP, xóa thư mục upstream cùng dự án gốc, mở bản giải nén rồi đánh pose animation; vertices khớp kết quả trước khi đóng gói. Lượt suite cuối hoàn thành 59/59 phép thử, không fail, error hoặc skipped, gồm thêm kiểm điểm cuối đường cong tóc và worker đóng luồng kết quả trước khi thoát; hash mã và binary giữ nguyên trong lượt.

Archive ứng dụng chứa các file độc lập sau giải nén. Fixture đã kiểm inode riêng và xác nhận sửa một file không làm đổi file khác có nội dung ban đầu giống nhau. Các clip encoder lỗi cũ được giữ riêng dưới diagnostics/encoder-simd-failure cùng nhãn FAILED và báo cáo nguyên nhân; clip chính dùng encoder đã sửa.

## Sửa kiểm tra tham số render

Renderer hiện từ chối tham số chưa được triển khai ngay khi đọc cấu hình. Ví dụ: denoiser với giá trị NRD_REBLUR và max_diffuse_bounces trả UnsupportedFeature; không chỉ chép yêu cầu vào metadata rồi bỏ qua. Các cấu hình hợp lệ giữ nguyên cách thực thi.

Thay đổi kiểm tra này làm hash mã renderer khác với các lượt capture trước. Metadata ảnh cũ được giữ nguyên theo thời điểm capture; không gắn lại hash mới để coi ảnh cũ là kết quả của mã mới. Với frame có implementation_sha256, dùng chính trường đó để đối chiếu. Frame cũ chưa có trường này không được điền hash ngược bằng suy đoán.

## Sửa điểm cuối đường cong tóc

Ở đầu mút có tọa độ v bằng 1, phần tính đạo hàm đường cong trong Mitsuba 3.9.1 có thể đọc phần tử nằm ngay ngoài mảng segment. Lỗi được tái hiện từ một tập điểm nhỏ và đúng batch của ảnh portrait từng dừng. Studio dùng một plugin native riêng, sửa phép chọn segment về phần tử cuối hợp lệ và giữ tham số đầu mút bằng 1. Nguồn upstream và plugin upstream được giữ nguyên; mã sửa, patch, cờ build và giấy phép nằm trong runtime/sources/imaginery-bsplinecurve.

Bản sửa vượt 47 kiểm tra endpoint và nội đoạn, giữ toàn bộ 4.900 control points và bán kính. Hai batch không lỗi lân cận khớp plugin gốc từng bit trên RGB và AOV. Batch từng gây lỗi và adapter đã cài đều hoàn tất với 12 kênh hữu hạn. Metadata frame mới ghi SHA của plugin thực tế. Lượt portable cuối cũng nạp plugin và đánh giá endpoint từ thư mục đã di chuyển.

Nếu worker kết thúc trước khi trả kết quả, studio giữ exit code, signal và đường dẫn log sau khi đợi tiến trình thoát trong khoảng ngắn. Thông báo lỗi có thể đối chiếu với worker.log; job thành công và cancel vẫn dùng đường xử lý riêng đã kiểm tra.

## Các mục chưa đủ bằng chứng nghiệm thu

- Q07: portrait native 4K 256 spp đã hoàn tất, xác nhận một capture ở mức mẫu khởi đầu của protocol. Chưa có chuỗi hội tụ RAW4K với hai lần tăng mẫu liên tiếp, seed độc lập và thống kê mọi tile/ROI theo protocol. Một frame ở 256 spp không tự chứng minh hội tụ.
- Video: preset gốc vẫn là 3840 × 2160, 15 giây, 30 fps, 450 frame và giữ image sequence. Lượt 450 frame ở 960 × 540, 16 spp mỗi frame đã hoàn tất trong 2.838,831 giây trên VM, có chuyển động camera thực. Bộ kiểm tra giải mã độc lập vượt 9.474 mục đối chiếu, giữ đủ PNG và metadata; sai số RGB trung bình lớn nhất giữa một frame MP4 và PNG nguồn là 2,3084 trên thang 255. Đây là phép kiểm chức năng ở cấu hình riêng; không thay thế preset video 4K.
- Chưa có bộ bằng chứng hoàn chỉnh cho sáu góc, hai cận cảnh, sửa trước/sau và clip 15 giây của từng cảnh.
- Chưa thực hiện đủ 36 lượt đối chứng A/B/C theo protocol cùng model, prompt và ngân sách. Chưa xác nhận các ngưỡng thắng cặp hoặc lợi ích năng lực AI.
- Chưa có chấm đầy đủ theo rubric thị giác để xác nhận mức ngang Bodycam/GTA VI hoặc chất lượng AAA. Vật liệu da dùng mô hình bề mặt và thể tích đơn giản, chưa phải BSSRDF giải phẫu đã hiệu chuẩn.
- Chưa nghiệm thu toàn bộ 107 bước. Các phép kiểm chức năng, ảnh đã xem và bản chạy trên VM không tự chuyển thành pass cho các gate còn thiếu.

## Hồ sơ đi kèm

- [Ảnh thực và số đo từng cảnh](../REVIEW.html).
- [Kiểm tra chức năng](FUNCTIONAL_QA.md), [ghi nhận hình ảnh](SCENE_REVIEW.md) và [đối chiếu phần chưa đủ bằng chứng](../evidence/review/qualification-evidence-audit.json).
- [Hướng dẫn chạy](RUNNING.md), [API agent](AGENT_API.md), [API recipe](RECIPE_API.md).
- [Hợp đồng đích máy ảo](VM_IMPLEMENTATION_CONTRACT.md); workflow và preset gốc được giữ trong governance/baseline và governance/profiles.
