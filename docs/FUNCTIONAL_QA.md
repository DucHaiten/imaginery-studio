# Kiểm tra chức năng: desktop và gói Linux CPU

## Release gate trên mã đã chốt

Toàn bộ tests/ đã chạy PASS 59/59: 0 failed, 0 error, 0 skipped. Wall time 77.48 giây. Lượt này dùng Python đi kèm ở chế độ -I, Qt offscreen, 2 render threads và không nhận PYTHONPATH. Hash mọi file app/tests được giữ nguyên suốt lượt kiểm tra.

JUnit và log nằm trong evidence/release; kết quả UI của lượt cuối nằm trong evidence/release/ui. Đây là gate kiểm tra mã và chức năng, không phải xác nhận toàn bộ 107 bước hoặc mức ảnh tương đương AAA. Các bộ kiểm tra chuyên biệt và bằng chứng trước đó được giữ dưới đây.

Kết quả: PASS. Lượt tích hợp gồm 4 bài kiểm tra UI trong 82.94 giây. Gate cuối cho inspector và camera profile gồm 1 bài trong 11.24 giây. Cả hai chạy bằng Python đi kèm gói, ở chế độ cô lập -I và Qt offscreen. Sự kiện chuột và bàn phím được gửi qua QTest.

Gate chuyển project chạy thêm 1 bài trong 0.64 giây bằng cùng runtime. Kiểm tra này dùng metadata job để xác minh queue, progress, show frame và pick của dự án trước không đi vào dự án đang mở; không chạy renderer.

## Giao diện và source

- Chọn đối tượng trong hierarchy; sửa inspector; undo và redo; nhận thay đổi từ một ProjectStore khác qua refresh.
- Sửa vật liệu, camera và chạy command JSON. Import scan OBJ thật; sửa transform giữ nguyên mesh; gắn PBR từ thư viện cục bộ.
- Chỉnh texture map gains ghi đúng source, giữ các đường dẫn map và có undo.
- PBR picker giữ normal convention của mesh import. Đối tượng sinh trong engine dùng biến thể normal riêng ở đủ 4K; hai biến thể vật liệu không ghi đè nhau.
- Array 513 × 513 hiện thành metadata readonly. Sửa transform/material không thay params hoặc geometry. Full JSON editor đọc đúng toàn bộ source, chỉ commit khi Apply hợp lệ, sửa một lần tăng một revision; Undo khôi phục hash gốc. Cancel và JSON lỗi không commit.
- Đổi camera profile nạp đủ distortion, chromatic aberration, grain, vignette và contrast mặc định. Sync giữ số đã lưu, chỉnh tay trước Apply được giữ và Neutral tắt các hiệu ứng lens. Badge phân biệt Source pose với timeline pose.
- Scrub và play nội suy timeline mà không ghi đè source. Import hai clip glTF, chọn clip, đổi tốc độ và chế độ lặp. Dùng cả camera preset dạng flat và nested.
- Render native tạo PNG cùng EXR tuyến tính. Bấm ảnh sau khi camera source đã đổi vẫn pick đúng snapshot và camera của ảnh cũ.
- Pixel pick chạy trong process riêng sau khi giải phóng native renderer đang giữ cache; đường pick không tải bitmap vật liệu.
- Fly di chuyển camera; Walk dùng capsule FCL và dừng tại mesh của vách trong cảnh.
- Xuất GLB, ZIP dự án và MP4 hai frame qua tác vụ thật. Cancel kết thúc render đang chạy.
- ZIP dự án giữ canonical glTF cùng buffer, texture, license, provenance original và animation qua geometry.import_record. Regression xóa cả thư mục nguồn gốc và dự án trước khi mở ZIP; asset hash và hình học tại thời điểm clip vẫn khớp.
- Video output có width, height và samples riêng, mặc định 3840 × 2160 và 256 samples cho cả source mới lẫn source cũ thiếu ba trường. Save output settings giữ cấu hình qua Save/Open và không thay Render settings hoặc Final image output. Hành động Export video đã xuất MP4 thật ở cấu hình thử 96 × 64, 2 samples đã lưu.
- Native worker được tái dùng; sau cancel, job tiếp theo tạo process mới. Đóng cửa sổ kết thúc process đang giữ cache.
- Export xếp hàng sau native render đang chạy. Render hoàn thành bình thường; worker đang giữ cache được giải phóng trước khi process export bắt đầu.
- Save rồi mở lại giữ source, ảnh retained và lịch sử job. Reference được hiển thị trong panel riêng.

- Open chuyển sang dự án thứ hai có entity trùng ID: queue chỉ hiện job của dự án hiện tại; show/present job cũ bị từ chối; callback progress và pick cũ không đổi chọn đối tượng. RenderManager nhận source_id của dự án mới.

## Native worker và endpoint curve

Hai regression dùng process con thật đóng stdout trước khi thoát: một process trả mã 7, process còn lại nhận SIGTERM. Manager đợi reap trong nhánh EOF rồi giữ exit code, signal, log và job metadata. Không kích hoạt SIGSEGV thật trong hai test này. Các bài tái dùng worker và hủy render vẫn chạy trong suite cuối.

Regression curve kiểm đúng control points, số primitive, vị trí endpoint và các đạo hàm hữu hạn tại global v = 1. Native plugin sửa giới hạn chỉ số segment của endpoint; không giảm hình học hoặc samples. SHA256 plugin được giữ nguyên suốt suite. Phạm vi bài này là endpoint đã tái hiện lỗi.

## Editor Python Recipes

- Open chép Python source vào thư mục recipes của dự án; Open và Save không thực thi chương trình.
- Run thực thi build(scene) trong process riêng, tạo mesh bevel thật và commit bằng một giao dịch source.
- Sửa kích thước rồi chạy lại cập nhật object có cùng ID. Undo khôi phục hình học trước đó; undo thêm một lần gỡ kết quả recipe ban đầu.
- Script phát sinh lỗi giữ nguyên toàn bộ source, kể cả revision. Cancel dừng một script đã vào build(scene); PID con đã kết thúc và kết quả chưa commit.
- Python source được giữ nguyên khi mở lại dự án.

## Temporal motion blur trong video

tests/test_video.py chạy PASS bằng runtime đi kèm trong 1.02 giây theo JUnit của suite cuối. Bài kiểm tra render một sphere chuyển động ở 96 × 64, tổng 8 samples. Với shutter 0.5 giây, hai trạng thái ở 0.375 và 0.625 giây có snapshot hash khác nhau và được tích lũy trong EXR tuyến tính. EXR hữu hạn và khác render tức thời cùng thời điểm giữa frame; FFmpeg mã hóa MP4 thật. Cả MP4 temporal và instant được giải mã bằng binary đi kèm và decoder hệ thống, rồi so RGB từng frame với PNG gốc.

## Chạy sau khi di chuyển thư mục

Gói đã chạy tại một thư mục khác có dấu cách trong tên. Python -I không nhận PYTHONPATH; PATH chỉ chứa runtime/bin, /usr/bin và /bin. 20 lệnh CLI/MCP đã hoàn thành với mã thoát 0. Module và thư viện native đang nạp không trỏ về runtime phát triển.

Đây là lượt portable lịch sử. Kiểm MP4 của lượt này chỉ bao gồm tạo file, container và số frame; lỗi chroma được phát hiện sau đó. Bản encoder và các MP4 đã được sửa, còn gate release bên dưới kiểm cả RGB sau decode. Report lịch sử giữ chú thích về phạm vi ban đầu.

- Node/Ink biên dịch lại vách sau khi đổi cửa mở từ 1 m thành 1.2 m; hash hình học thay đổi, pixel_bake là false.
- Renderer CPU tạo PNG 128 × 80 và EXR tuyến tính ở 4 samples, có khử nhiễu CPU.
- Import scan OBJ cục bộ, xuất GLB, đóng ZIP và truy vấn va chạm FCL chạy trong gói đã di chuyển.
- FFmpeg đi kèm tạo MP4 từ hai frame native. Qt chụp được cửa sổ với ảnh retained. MCP trả image block của frame thật.

- Resolver ảnh ưu tiên file trong thư mục job đã di chuyển, kể cả khi đường dẫn tuyệt đối cũ vẫn tồn tại.

## Kiểm tra gói release hiện tại

Gói tại /workspace/scratch/88f8658824c9/release-stage/Imaginery_Studio_VM đã chạy đủ 21 lệnh CLI/MCP, native PNG/EXR, video hai frame và Qt smoke bằng runtime nằm trong chính gói. SHA256 mọi file app/imaginery Python cùng ba launcher được ghi trong evidence/release/portable/verification.json, giữ nguyên suốt lượt kiểm tra và khớp mã app trong suite cuối. Workspace kiểm tra nằm ngoài sáu dự án phát hành.

Gate portable hiện tại giải mã cả hai frame bằng FFmpeg đi kèm và decoder hệ thống rồi so RGB với PNG native gốc. MAE cao nhất 2.4102/255, dưới ngưỡng phát hiện sai màu 16/255. Hash encoder và runtime manifest cũng giữ nguyên suốt lượt.

Runtime probe đã load native curve plugin từ chính thư mục release, tạo một curve nhỏ và đánh giá endpoint v = 1 với kết quả hữu hạn. /proc/self/maps xác nhận binary plugin đang nạp nằm trong gói; hash plugin khớp suite cuối và giữ nguyên trong lượt portable.

studio-final.png được chụp lại bằng UI hiện tại bằng runtime hiện tại, hiển thị retained frame native 3840 × 2160, 256 samples của portrait revision 17. Lượt chụp không tạo native job mới và không sửa source. Hash PNG thực tế khớp metadata; hash UI khớp suite cuối. Bản capture trước được giữ riêng theo đường dẫn previous_capture trong record; hash của lượt cũ không được ghi lại bằng mã mới.

## Video thao tác UI thật

evidence/ui/functional-walkthrough.mp4 có 466 frame, 8 fps, dài 58.25 giây ở 1600 × 980. Video được ghi bằng QTimer từ cửa sổ Qt với sự kiện QTest, chạy bằng Python và module của gói đã di chuyển.

Thao tác đã thực hiện: chọn đối tượng; sửa vị trí và undo; viết, lưu và chạy Python recipe; thêm hai key camera và scrub; render native; xuất ZIP dự án; lưu rồi đóng/mở lại. Frame cuối có native job completed và source cùng revision. FFmpeg đi kèm mã hóa H.264; ffprobe độc lập xác nhận số frame, kích thước và thời lượng. Cảnh trong clip là fixture nhỏ để kiểm tra chức năng.

Walkthrough hiện tại được ghi lại bằng UI cuối và encoder đã sửa. ui-freeze.json xác nhận hash UI lúc ghi trùng hash code cuối. Bản quay trước có màu MP4 lỗi được giữ trong diagnostics/encoder-simd-failure với trạng thái lỗi rõ ràng.

## Kiểm màu encoder và MP4

Lượt kiểm cũ chỉ xác nhận file, container và số frame. Kiểm decode độc lập sau đó phát hiện chroma MP4 sai. C probe RGB24 sang YUV420P đã tái hiện lỗi trực tiếp trong libswscale, không qua PNG decoder hay x264. Bỏ riêng cờ MMXEXT cho kết quả trùng scalar; config --disable-x86asm trước đó vẫn bật inline MMXEXT.

FFmpeg được build lại từ cùng source với --disable-asm. Trước khi thay binary, chart RGB đã được encode/decode và đối chiếu bằng cả binary mới lẫn decoder hệ thống. Bản lỗi, cấu hình cũ và bằng chứng nằm trong diagnostics/encoder-simd-failure cùng evidence/release/encoder-color.

Walkthrough mới giữ đủ 466 PNG nguồn cùng SHA256. Decoder độc lập so từng frame MP4 với PNG tương ứng; MAE cao nhất 1.4985/255. Báo cáo chi tiết là functional-walkthrough-decode-verification.json. Test video và gate portable cuối cũng kiểm RGB thực. Đây là kiểm tính toàn vẹn màu khi encode, không phải chứng nhận chất lượng AAA.

## Tạo mới cả sáu preset

Gate source chạy cùng API create_preset mà nút Create scene sử dụng, trong một thư mục độc lập mới, mỗi preset dùng một process Python -I đi kèm gói. Cả 6 preset tạo thành công trong 142.97 giây; peak worker RSS 1090.41 MB.

Đã kiểm schema source, ID entity/light không trùng, ID asset và target timeline hợp lệ, mọi đường dẫn file thực thi tồn tại, dependency của model.gltf canonical đầy đủ, font được đọc từ assets/fonts trong gói và Save/Open giữ nguyên SHA256 source. Bản original.gltf hoặc original.glb giữ byte provenance được đối chiếu hash riêng. Các hàm render native, prepare_snapshot và bake_field_material bị chặn trong gate; không hàm nào bị gọi. Chuyển normal convention đủ độ phân giải nguồn vẫn chạy khi tạo vật liệu.

Chi tiết từng preset và hash code nguồn nằm trong evidence/portable/presets-source/summary.json.

## Kiểm tra file và dependency

Thư viện asset hiện tại: 25 asset, 113 file, 849.45 MB đã đối chiếu SHA256 và byte size, không sai lệch. Catalogue gồm coast_rocks_02 ở 8K và HDRI forest_slope. Các bản nguồn độ phân giải trước được giữ riêng, không tính trùng vào catalogue hiện tại.

Runtime: 6627 file, 1,351,090,918 byte. Đã đối chiếu 6641 file runtime và font, không sai lệch. Dependency Python không thiếu package hoặc lệch version constraint; audit ELF không còn link unresolved.

Có 68 bản license và notice bổ sung từ upstream, kèm URL, revision và hash. Source archive cùng cấu hình build của FFmpeg/x264 nằm trong runtime/sources.

Source pack của native curve plugin nằm trong runtime/sources/imaginery-bsplinecurve, gồm nguồn upstream, bản vá, header đã pin, giấy phép và tham số build. Binary cài đặt cùng SHA256 được ghi riêng ở runtime/native/CURVE_PLUGIN.json.

## Hồ sơ kiểm tra

evidence/functional-qa.json giữ phạm vi, các kết quả và SHA256 của báo cáo đầu vào. Chi tiết thao tác UI nằm trong evidence/ui. Kiểm tra thư mục di chuyển và dependency nằm trong evidence/portable. Ảnh regression dùng cảnh thử chức năng với kích thước ghi trong metadata. studio-dayroom.png và studio-hallway.png là cửa sổ UI hiển thị frame native 960 × 540 từ hai preset, kèm file JSON ghi job và revision.
