# Chạy Imaginery Studio

Từ v0.2.0, Studio có bộ chạy Windows x64 và bản cập nhật Linux x86_64. Windows mở bằng run-studio.cmd; hướng dẫn runtime, giải nén và các tệp đi kèm ở WINDOWS.md. Các lệnh .sh bên dưới áp dụng cho Linux. Python, Node.js, LLVM, renderer, Qt, bộ khử nhiễu, FFmpeg và tài nguyên mẫu nằm trong bộ đóng gói đầy đủ.

Nền Linux đã kiểm tra là x86_64, glibc 2.41. Kết quả native Windows và hệ điều hành thực thi được ghi trong evidence/windows/report.json của gói Windows. Giao diện dùng Qt Widgets; render chọn Mitsuba LLVM/Embree trên CPU, Mitsuba CUDA/OptiX trên NVIDIA hoặc LuxCore OpenCL trên GPU tương thích.

Native curve plugin được biên dịch cho baseline Haswell, gồm AVX2 và FMA3, khớp cấu hình wheel upstream đi kèm. CPU của máy ảo đã dùng để kiểm tra đáp ứng cấu hình này. Identity binary và nguồn bản sửa nằm trong runtime/native/CURVE_PLUGIN.json.

## Mở studio

Giải nén toàn bộ vào một thư mục có quyền ghi. Trong terminal tại thư mục đó, chạy:

./run-studio.sh

Nếu công cụ giải nén bỏ quyền chạy, dùng chmod +x run-studio.sh start-agent-mcp.sh runtime/cpython/bin/python3.12 runtime/bin/node runtime/bin/ffmpeg trước khi chạy.

Để mở một dự án cụ thể:

./run-studio.sh --project projects/01_hallway

Mỗi dự án chứa project.json, asset cục bộ, hình học, lịch sử sửa và các lần render. Nút Save lưu source; các thay đổi qua inspector và command cũng được ghi bằng giao dịch có undo/redo.

## Điều khiển

- Chọn đối tượng trong Scene hoặc bấm lên một bề mặt trong ảnh render. Khi bấm ảnh, studio truy vấn đúng source và camera đã tạo ra ảnh đó.
- Object sửa vị trí, góc quay, tỉ lệ, tham số hình học, vật liệu hoặc ánh sáng. Apply xác nhận thay đổi source.
- Tham số có array lớn được hiện thành bản tóm tắt readonly, gồm kích thước grid. Apply transform hoặc material giữ nguyên toàn bộ dữ liệu này. Open full JSON editor nạp dữ liệu đầy đủ; Apply parameter edits ghi sửa đổi thành một bước undo. Cancel hoặc JSON không hợp lệ không đổi source.
- Materials cung cấp các bộ PBR đã lưu cục bộ. Apply to selected object sao chép map và thông tin nguồn vào dự án.
- Trong Material, Base color, Roughness, Metallic và Opacity là giá trị dùng khi không có map tương ứng. Nếu đã gắn map, chỉnh Texture map gains để thay đổi màu hoặc cường độ kênh đó; gain 1 giữ nguyên giá trị map nguồn.
- Camera có các góc nhìn được lưu trong từng cảnh. Use camera view áp dụng góc nhìn đã chọn. HDRI nằm ở cuối tab Camera.
- Đổi Display profile nạp các giá trị mặc định của profile vào controls. Có thể chỉnh tiếp trước khi Apply camera. Mở lại dự án giữ các giá trị đã lưu. Neutral tắt distortion, chromatic aberration, grain và vignette; contrast bằng 1.
- Right drag xoay góc nhìn; middle drag tịnh tiến; bánh xe tiến/lùi. WASD di chuyển, Q/E đổi độ cao trong Fly. F đặt camera nhìn vào đối tượng đã chọn. Alt + bánh xe phóng ảnh đang xem mà không đổi camera.
- Walk dùng capsule cao 1.75 m, bán kính 0.22 m và truy vấn va chạm FCL với hình học của cảnh. Eye height là 1.65 m. Fly di chuyển tự do.
- Timeline cho phép đặt keyframe và xem chuyển động theo thời gian. Scrub hoặc Play xem pose từ keyframes. Sửa camera trực tiếp chuyển về Source pose. Playback không tự ghi đè source.
- Model GLB/glTF có animation được nhập cùng clip nguồn. Hàng Clip trong Timeline chọn clip, thời điểm bắt đầu, tốc độ, lặp và bật/tắt. Skin và morph được tính thành hình học tại thời điểm render; source gốc vẫn được giữ trong dự án.
- Render queue giữ lịch sử job, revision, ảnh và thời gian thực thi. Cancel dừng tác vụ đang chạy. Một ảnh của revision cũ được ghi rõ trên viewport.
- Open project đổi queue sang lịch sử của dự án đang mở. Job của dự án trước không được hiển thị hoặc pick vào đối tượng của dự án mới.
- References hiển thị ảnh tham khảo ở panel riêng. Ảnh tham khảo không được dùng làm ảnh viewport.
- Recipes là editor Python cho def build(scene). Open chép script ngoài vào project/recipes; Save giữ mã trong dự án. Chỉ Run recipe thực thi mã và áp dụng kết quả thành một giao dịch có undo. API trong tab dẫn tới tài liệu về material, pbr, box, wall, light, import_asset và camera. Lỗi script giữ nguyên source của cảnh; Render queue ghi trạng thái và lỗi.

## Render và xuất

Trong tab Render, Render device có Automatic device và danh sách thiết bị thực được phát hiện. Refresh devices dò lại runtime và driver. Chọn thiết bị rồi bấm Apply render settings để lưu. Preview, Render, Final image output và Export timeline MP4 đều nhận lựa chọn này. Metadata của frame ghi backend, thiết bị và sampling đã thực hiện. Nếu chọn một GPU cụ thể mà không có driver hoặc thiết bị tương thích, job báo lỗi thay vì đổi sang CPU.

Preview dùng cùng renderer, hình học, ánh sáng và vật liệu, ở 480 × 270 và 8 samples. Độ phân giải này phục vụ chỉnh cảnh. Render dùng các thông số trong tab Render. Export / Render final output dùng phần Final image output, mặc định 3840 × 2160 và 256 samples.

Mỗi job giữ ảnh PNG, EXR tuyến tính, snapshot source đã biên dịch và metadata. Tốc độ phụ thuộc vào cảnh, samples và thiết bị render. Giao diện xử lý thao tác độc lập với tiến độ tính ánh sáng. Các backend có ánh xạ BSDF riêng; metadata và tài liệu GPU ghi những tham số khác nhau hoặc chưa hỗ trợ.

Export có PNG, EXR, GLB, ZIP dự án và MP4 timeline. MP4 được tạo từ các frame render riêng rồi mã hóa bằng FFmpeg/x264. Nhóm Video output có Video width, Video height và Video samples per pixel riêng, mặc định 3840 × 2160 và 256 samples. Frame rate và Video duration đặt số frame. Chỉnh cấu hình rồi bấm Save output settings; Export timeline MP4 dùng cấu hình video đã lưu, độc lập với độ phân giải Preview, Render và Final image output. Job xuất chạy trong tiến trình riêng và có trạng thái trong Render queue.

ZIP dự án giữ cả nguồn model đã nhập, buffer, ảnh, giấy phép, clip animation và các file mà import record tham chiếu. Bản giải nén dùng đường dẫn trong dự án; không cần thư mục đã dùng để nhập model ban đầu. Các field manifest được đóng gói cùng mask và height map liên quan.

Dự án cũ chưa có ba trường video dùng mặc định 4K/256 khi mở; việc đọc mặc định này không tự đổi source hoặc revision. CLI/MCP có thể truyền settings cụ thể cho lần xuất; các giá trị truyền trực tiếp được ưu tiên hơn preset video đã lưu.

Shutter trong Camera đặt thời gian phơi sáng cho video timeline. Khi shutter lớn hơn 0, video lấy mẫu chuyển động tại các thời điểm trong khoảng phơi sáng và tích lũy ánh sáng tuyến tính trước khi khử nhiễu. Still render dùng một thời điểm. Export chờ native render đang chạy hoàn thành, sau đó giải phóng scene cache trước khi bắt đầu process xuất.

## Máy ảo không có màn hình

Nếu không có DISPLAY hoặc WAYLAND_DISPLAY, launcher dùng Qt offscreen. Để lấy ảnh chụp cửa sổ:

./run-studio.sh --project projects/01_hallway --offscreen --smoke studio.png

Lệnh dùng frame đã lưu nếu dự án có frame; nếu chưa có, studio render một preview thật rồi chụp cửa sổ. Cùng một giao diện đã được kiểm tra bằng QTest với sự kiện chuột và bàn phím. Để hiển thị cửa sổ trực tiếp cần phiên desktop X11 hoặc Wayland.

## CLI và agent

Đọc source:

./run-studio.sh --cli --project projects/01_hallway state

Render từ CLI:

./run-studio.sh --cli --project projects/01_hallway render --width 960 --height 540 --spp 32 --denoise

Mở MCP stdio:

./run-studio.sh --cli --project projects/01_hallway serve-mcp

Agent dùng cùng command path với giao diện. Commands nhận JSON có name và args. Các thao tác đọc scene, sửa source, render, đọc ảnh, crop, pick, import và export đều gọi chức năng thật. Studio không đi kèm trọng số language model; model ngoài kết nối bằng CLI hoặc MCP.

## Kiểm tra gói

runtime/PACKAGE_MANIFEST.json chứa phiên bản, SHA256 và byte size của các file runtime. runtime/native_dependencies.json ghi dependency ELF và các plugin tùy chọn không dùng trong ứng dụng CPU. Gói dùng bộ thư viện của hệ điều hành cho glibc và ELF loader.

evidence/release/portable/verification.json ghi gate cuối trên gói đổi vị trí, với bundled Python -I, không PYTHONPATH và PATH giới hạn. Kiểm tra gồm biên dịch lại cửa mở bằng Node/Ink, PNG và EXR native, khử nhiễu CPU, import scan nguồn, xuất GLB và ZIP, va chạm FCL, MP4 hai frame, giao diện Qt offscreen và MCP trả ảnh thật. Hai frame MP4 được giải mã bằng FFmpeg đi kèm và decoder hệ thống khi có, rồi đối chiếu RGB với PNG native đầu vào. Runtime probe load native curve plugin từ gói và kiểm endpoint v = 1. Report giữ hash code, encoder, plugin và runtime manifest.

evidence/release/ui/qtest-report.json và asset-ui-report.json ghi các thao tác UI của suite cuối, gồm undo/redo, timeline, picking snapshot cũ, Walk, import scan, PBR picker, cancel và export. Các lượt trước được giữ trong evidence/ui và evidence/portable với phạm vi của từng lượt.

evidence/ui/inspector-ui-report.json ghi kiểm tra array 513 × 513, full JSON editor và các camera profile. evidence/ui/functional-walkthrough.mp4 ghi thao tác Qt thật từ gói đã di chuyển: sửa và undo, viết/chạy recipe, keyframe, render, xuất ZIP rồi lưu và mở lại. Clip gồm 466 frame ở 8 fps, dài 58,25 giây. PNG nguồn của mọi frame được giữ cùng SHA256; functional-walkthrough-decode-verification.json ghi kết quả giải mã và so màu từng frame. Báo cáo ghi hash mã tại thời điểm quay. Clip dùng cảnh nhỏ để kiểm tra chức năng; ảnh từng cảnh được giữ riêng cùng metadata render.

## Kiểm tra lại sau khi giải nén

Đứng trong thư mục studio đã giải nén, dùng runtime đi kèm để xem cấu hình kiểm tra mà chưa chạy native:

./runtime/cpython/bin/python3.12 -I tools/verify_portable.py --package . --work-dir ../imaginery-release-check --evidence ../imaginery-release-check/evidence --plan

Bỏ --plan để chạy kiểm tra đầy đủ. Verifier dùng nguyên gói ở --package, không xóa hoặc sao chép đè thư mục đó. Chọn một --work-dir mới; các project thử và runtime probe được tạo trong thư mục này, tách khỏi sáu project đi kèm. Báo cáo, log, ảnh native, EXR và clip thử nằm trong --evidence.

Thêm --manifest-only thay cho --plan để chỉ đối chiếu SHA256 và byte size của runtime/font, không render. Lượt đầy đủ có native render nhỏ, kiểm hình học Node/Ink, import, GLB/ZIP, va chạm, MP4 cùng đối chiếu RGB sau decode, Qt offscreen và MCP. Kết quả của lượt mới nằm trong verification.json; không suy ra hoàn thành từ các báo cáo lịch sử đã đóng gói.

## Nguồn và giấy phép

runtime/THIRD_PARTY_NOTICES.txt và các thư mục licenses giữ thông tin phần mềm được tích hợp. FFmpeg và x264 có source archive và cấu hình build đi kèm tại runtime/sources. Asset có tác giả, giấy phép và hash riêng trong assets/library/manifest.json và NOTICES.txt. Phần mềm tích hợp và tài nguyên nguồn không được trình bày như do Imaginery tự viết hoặc tự tạo.
